// Setup:
//   dotnet new console -n RagPdf && cd RagPdf
//   dotnet add package PdfPig
//   (replace Program.cs with this file)
//
// Usage:
//   dotnet run -- <pdfFolderOrFile> <output.json> [chunkSize=1000] [overlap=100]

using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using UglyToad.PdfPig;
using UglyToad.PdfPig.DocumentLayoutAnalysis.TextExtractor;

if (args.Length < 2)
{
    Console.WriteLine("Usage: ProcessPdf <pdfFolderOrFile> <output.json> [chunkSize=1000] [overlap=100]");
    return 1;
}

string input = args[0];
string outputPath = args[1];
int chunkSize = args.Length > 2 ? int.Parse(args[2]) : 1000;
int overlap = args.Length > 3 ? int.Parse(args[3]) : 100;
string? dbPath = args.Length > 4 ? args[4] : null;



if (chunkSize <= 0) throw new ArgumentException("chunkSize must be > 0");
if (overlap < 0 || overlap >= chunkSize) throw new ArgumentException("overlap must be >= 0 and < chunkSize");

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
    var stats = new ChunkIndexer(dbPath).Index(results);
    Console.WriteLine($"DB: {stats.Inserted} inserted, {stats.Updated} updated, " +
                      $"{stats.Skipped} skipped, {stats.Deleted} deleted");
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