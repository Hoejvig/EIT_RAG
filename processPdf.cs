// Setup:
//   dotnet new console -n RagPdf && cd RagPdf
//   dotnet add package PdfPig
//   (replace Program.cs with this file)
//
// Usage:
//   dotnet run -- <pdfFolderOrFile> <output.json> [chunkSize=1000] [overlap=100] [dbPath]

using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using UglyToad.PdfPig;
using UglyToad.PdfPig.DocumentLayoutAnalysis.TextExtractor;

const string usage = "Usage: dotnet run -- <pdfFolderOrFile> <output.json> [chunkSize=1000] [overlap=100] [dbPath]";

if (args.Length < 2 || args.Length > 5)
{
    Console.Error.WriteLine(usage);
    return 1;
}


foreach(var arg in args)
{
  Console.WriteLine($"Arg: {arg}");
}

string input = args[0];
string outputPath = args[1];
int chunkSize = 1000;
int overlap = 100;
if (args.Length > 2 && !int.TryParse(args[2], out chunkSize))
{
    Console.Error.WriteLine($"Invalid chunkSize '{args[2]}': expected an integer as the third argument.");
    Console.Error.WriteLine(usage);
    return 1;
}
if (args.Length > 3 && !int.TryParse(args[3], out overlap))
{
    Console.Error.WriteLine($"Invalid overlap '{args[3]}': expected an integer as the fourth argument.");
    Console.Error.WriteLine(usage);
    return 1;
}
string? dbPath = args.Length > 4 ? args[4] : null;
Console.WriteLine($"Input: {input}, Output: {outputPath}, chunkSize: {chunkSize}, overlap: {overlap}, dbPath: {dbPath ?? "(none)"}");



if (chunkSize <= 0 || overlap < 0 || overlap >= chunkSize)
{
    Console.Error.WriteLine("chunkSize must be > 0; overlap must be >= 0 and < chunkSize.");
    Console.Error.WriteLine(usage);
    return 1;
}

IEnumerable<string> pdfFiles =
    File.Exists(input) ? new[] { input }
    : Directory.Exists(input) ? Directory.EnumerateFiles(input, "*.pdf", SearchOption.AllDirectories)
    : throw new FileNotFoundException($"Input not found: {input}");

var results = new List<PdfDocumentResult>();

foreach (var path in pdfFiles.OrderBy(p => p))
{
    try
    {
        string raw = PdfProcessor.ExtractText(path);
        string docId = PdfProcessor.StableId(path);

        var chunks = PdfProcessor.Chunkify(raw, chunkSize, overlap)
            .Select((text, i) => new ChunkResult($"{docId}_{i}", text))
            .ToList();

        results.Add(new PdfDocumentResult(docId, raw, chunks));
        Console.WriteLine($"{Path.GetFileName(path)}: {raw.Length} chars -> {chunks.Count} chunks");
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Failed to process {path}: {ex.Message}");
    }
}

File.WriteAllText(outputPath, JsonOutput.Serialize(results), new UTF8Encoding(false));
if (dbPath is not null)
{
    var indexer = new ChunkIndexer(dbPath);
    var stats = indexer.Index(results);
    Console.WriteLine($"DB: {stats.Inserted} inserted, {stats.Updated} updated, " +
                      $"{stats.Skipped} unchanged (already indexed), {stats.Deleted} deleted");
    int pendingEmbeddings = indexer.CountPendingEmbeddings();
    if (pendingEmbeddings > 0)
    {
        Console.WriteLine($"DB: {pendingEmbeddings} chunk(s) need embeddings. PDF indexing does not generate embeddings.");
        Console.WriteLine($"Next: python embed_chunks.py \"{dbPath}\"");
    }
}
Console.WriteLine($"Wrote {results.Count} document(s) to {outputPath}");
return 0;

// ---------------------------------------------------------------------------

record ChunkResult(string Id, string Text);

record PdfDocumentResult(string Id, string Raw, List<ChunkResult> Chunks);

static class JsonOutput
{
    public static string Serialize(List<PdfDocumentResult> documents)
    {
        var json = new StringBuilder("[\n");
        for (int i = 0; i < documents.Count; i++)
        {
            var document = documents[i];
            json.Append("  {\n    \"id\": ").Append(Quote(document.Id));
            json.Append(",\n    \"raw\": ").Append(Quote(document.Raw));
            json.Append(",\n    \"chunks\": [");
            for (int j = 0; j < document.Chunks.Count; j++)
            {
                var chunk = document.Chunks[j];
                json.Append(j == 0 ? "\n" : ",\n");
                json.Append("      {\"id\": ").Append(Quote(chunk.Id));
                json.Append(", \"text\": ").Append(Quote(chunk.Text)).Append('}');
            }
            if (document.Chunks.Count > 0) json.Append('\n').Append("    ");
            json.Append("]\n  }");
            if (i < documents.Count - 1) json.Append(',');
            json.Append('\n');
        }
        return json.Append(']').ToString();
    }

    static string Quote(string value)
    {
        var json = new StringBuilder(value.Length + 2).Append('"');
        foreach (char c in value)
        {
            switch (c)
            {
                case '"': json.Append("\\\""); break;
                case '\\': json.Append("\\\\"); break;
                case '\b': json.Append("\\b"); break;
                case '\f': json.Append("\\f"); break;
                case '\n': json.Append("\\n"); break;
                case '\r': json.Append("\\r"); break;
                case '\t': json.Append("\\t"); break;
                default:
                    if (c < ' ') json.Append("\\u").Append(((int)c).ToString("x4"));
                    else json.Append(c);
                    break;
            }
        }
        return json.Append('"').ToString();
    }
}

static class PdfProcessor
{
    /// <summary>Extracts text from all pages and normalizes whitespace.</summary>
    public static string ExtractText(string path)
    {
        using var doc = PdfDocument.Open(path);
        var sb = new StringBuilder();

        foreach (var page in doc.GetPages())
        {
            // ContentOrderTextExtractor gives a better reading order than page.Text
            sb.AppendLine(ContentOrderTextExtractor.GetText(page));
        }

        return NormalizeWhitespace(sb.ToString());
    }

    static string NormalizeWhitespace(string text) =>
        Regex.Replace(text, @"\s+", " ").Trim();

    /// <summary>
    /// Splits text into chunks of at most <paramref name="chunkSize"/> characters.
    /// Chunks end on a word boundary where possible, and consecutive chunks
    /// share roughly <paramref name="overlap"/> characters of context.
    /// </summary>
    public static List<string> Chunkify(string text, int chunkSize, int overlap)
    {
        var chunks = new List<string>();
        int start = 0;

        while (start < text.Length)
        {
            int end = Math.Min(start + chunkSize, text.Length);

            // Back up to the last space so we don't cut a word in half
            if (end < text.Length)
            {
                int lastSpace = text.LastIndexOf(' ', end - 1, end - start);
                if (lastSpace > start + chunkSize / 2) end = lastSpace;
            }

            string chunk = text[start..end].Trim();
            if (chunk.Length > 0) chunks.Add(chunk);

            if (end >= text.Length) break;

            // Step forward, keeping the overlap; always make progress
            start = Math.Max(end - overlap, start + 1);

            // Snap the new start to a word boundary
            if (start > 0 && !char.IsWhiteSpace(text[start - 1]))
            {
                int nextSpace = text.IndexOf(' ', start);
                if (nextSpace < 0) break;
                start = nextSpace + 1;
            }
        }

        return chunks;
    }

    /// <summary>Deterministic id from the file name, so re-runs give the same ids.</summary>
    public static string StableId(string path)
    {
        byte[] hash = SHA1.HashData(Encoding.UTF8.GetBytes(Path.GetFileName(path)));
        return Convert.ToHexString(hash)[..12].ToLowerInvariant();
    }
}
