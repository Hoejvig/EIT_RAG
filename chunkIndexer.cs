// Setup:
//   dotnet add package Microsoft.Data.Sqlite
//
// Uses the PdfDocumentResult / ChunkResult records from ProcessPdf.cs.


// overvej om jeg skal chunke til punktum/sætning. eller paragraph.

using System.Security.Cryptography;
using System.Text;
using Microsoft.Data.Sqlite;

internal record IndexStats(int Inserted, int Updated, int Skipped, int Deleted)
{
    public static IndexStats operator +(IndexStats a, IndexStats b) =>
        new(a.Inserted + b.Inserted, a.Updated + b.Updated, a.Skipped + b.Skipped, a.Deleted + b.Deleted);
}

internal class ChunkIndexer
{
    private readonly string _connectionString;

    public ChunkIndexer(string dbPath)
    {
        _connectionString = $"Data Source={dbPath}";
        EnsureSchema();
    }

    private SqliteConnection Open()
    {
        var conn = new SqliteConnection(_connectionString);
        conn.Open();

        // SQLite does not enforce foreign keys unless asked to, per connection
        using var pragma = conn.CreateCommand();
        pragma.CommandText = "PRAGMA foreign_keys = ON;";
        pragma.ExecuteNonQuery();
        return conn;
    }

    private void EnsureSchema()
    {
        using var conn = Open();
        using var cmd = conn.CreateCommand();
        cmd.CommandText = """
            CREATE TABLE IF NOT EXISTS documents (
                pdf_id TEXT NOT NULL PRIMARY KEY,
                raw    TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chunks (
                pdf_id       TEXT NOT NULL,
                chunk_id     TEXT NOT NULL,
                text         TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                embedding       BLOB,   -- written by embed_chunks.py (float32 vector)
                embedding_model TEXT,   -- which model produced it
                PRIMARY KEY (pdf_id, chunk_id),
                FOREIGN KEY (pdf_id) REFERENCES documents (pdf_id) ON DELETE CASCADE
            );
            """;
        cmd.ExecuteNonQuery();

        // Migration: add the embedding columns to a database created by an earlier version
        var columns = new HashSet<string>();
        using (var info = conn.CreateCommand())
        {
            info.CommandText = "PRAGMA table_info(chunks);";
            using var reader = info.ExecuteReader();
            while (reader.Read()) columns.Add(reader.GetString(1));
        }

        foreach (var (name, type) in new[] { ("embedding", "BLOB"), ("embedding_model", "TEXT") })
        {
            if (columns.Contains(name)) continue;
            using var alter = conn.CreateCommand();
            alter.CommandText = $"ALTER TABLE chunks ADD COLUMN {name} {type};";
            alter.ExecuteNonQuery();
        }
    }

    public IndexStats Index(IEnumerable<PdfDocumentResult> documents)
    {
        var total = new IndexStats(0, 0, 0, 0);
        foreach (var doc in documents)
            total += IndexDocument(doc);
        return total;
    }

    /// <summary>
    /// Indexes one document in a single transaction:
    /// new chunk -> insert, same chunk id with changed text -> update,
    /// unchanged chunk -> skip, chunk no longer in the document -> delete.
    /// </summary>
    public IndexStats IndexDocument(PdfDocumentResult doc)
    {
        using var conn = Open();
        using var tx = conn.BeginTransaction();

        // 1. Upsert the document row (needed for the foreign key)
        using (var cmd = conn.CreateCommand())
        {
            cmd.Transaction = tx;
            cmd.CommandText = """
                INSERT INTO documents (pdf_id, raw) VALUES ($pdf, $raw)
                ON CONFLICT (pdf_id) DO UPDATE SET raw = excluded.raw;
                """;
            cmd.Parameters.AddWithValue("$pdf", doc.Id);
            cmd.Parameters.AddWithValue("$raw", doc.Raw);
            cmd.ExecuteNonQuery();
        }

        // 2. Load what is already stored for this pdf: chunk_id -> content_hash
        var existing = new Dictionary<string, string>();
        using (var cmd = conn.CreateCommand())
        {
            cmd.Transaction = tx;
            cmd.CommandText = "SELECT chunk_id, content_hash FROM chunks WHERE pdf_id = $pdf;";
            cmd.Parameters.AddWithValue("$pdf", doc.Id);
            using var reader = cmd.ExecuteReader();
            while (reader.Read())
                existing[reader.GetString(0)] = reader.GetString(1);
        }

        int inserted = 0, updated = 0, skipped = 0;

        using var insert = conn.CreateCommand();
        insert.Transaction = tx;
        insert.CommandText = """
            INSERT INTO chunks (pdf_id, chunk_id, text, content_hash)
            VALUES ($pdf, $chunk, $text, $hash);
            """;
        var iPdf = insert.Parameters.Add("$pdf", SqliteType.Text);
        var iChunk = insert.Parameters.Add("$chunk", SqliteType.Text);
        var iText = insert.Parameters.Add("$text", SqliteType.Text);
        var iHash = insert.Parameters.Add("$hash", SqliteType.Text);

        using var update = conn.CreateCommand();
        update.Transaction = tx;
        update.CommandText = """
            UPDATE chunks
            SET text = $text, content_hash = $hash, embedding = NULL, embedding_model = NULL
            WHERE pdf_id = $pdf AND chunk_id = $chunk;
            """;
        var uPdf = update.Parameters.Add("$pdf", SqliteType.Text);
        var uChunk = update.Parameters.Add("$chunk", SqliteType.Text);
        var uText = update.Parameters.Add("$text", SqliteType.Text);
        var uHash = update.Parameters.Add("$hash", SqliteType.Text);

        // 3. Compare each chunk against the database
        foreach (var chunk in doc.Chunks)
        {
            string hash = Hash(chunk.Text);

            if (!existing.TryGetValue(chunk.Id, out var storedHash))
            {
                iPdf.Value = doc.Id;
                iChunk.Value = chunk.Id;
                iText.Value = chunk.Text;
                iHash.Value = hash;
                insert.ExecuteNonQuery();
                inserted++;
            }
            else if (storedHash != hash)
            {
                uPdf.Value = doc.Id;
                uChunk.Value = chunk.Id;
                uText.Value = chunk.Text;
                uHash.Value = hash;
                update.ExecuteNonQuery();
                updated++;
            }
            else
            {
                skipped++;
            }
        }

        // 4. Remove stale chunks (e.g. the PDF got shorter or was re-chunked)
        int deleted = 0;
        var currentIds = doc.Chunks.Select(c => c.Id).ToHashSet();
        using (var delete = conn.CreateCommand())
        {
            delete.Transaction = tx;
            delete.CommandText = "DELETE FROM chunks WHERE pdf_id = $pdf AND chunk_id = $chunk;";
            var dPdf = delete.Parameters.Add("$pdf", SqliteType.Text);
            var dChunk = delete.Parameters.Add("$chunk", SqliteType.Text);

            foreach (var staleId in existing.Keys.Where(id => !currentIds.Contains(id)))
            {
                dPdf.Value = doc.Id;
                dChunk.Value = staleId;
                deleted += delete.ExecuteNonQuery();
            }
        }

        tx.Commit();
        return new IndexStats(inserted, updated, skipped, deleted);
    }

    /// <summary>Counts stored chunks that still need an embedding.</summary>
    public int CountPendingEmbeddings()
    {
        using var conn = Open();
        using var cmd = conn.CreateCommand();
        cmd.CommandText = "SELECT COUNT(*) FROM chunks WHERE embedding IS NULL;";
        return Convert.ToInt32(cmd.ExecuteScalar());
    }

    /// <summary>Quick existence check for a single chunk.</summary>
    public bool ChunkExists(string pdfId, string chunkId)
    {
        using var conn = Open();
        using var cmd = conn.CreateCommand();
        cmd.CommandText = "SELECT 1 FROM chunks WHERE pdf_id = $pdf AND chunk_id = $chunk LIMIT 1;";
        cmd.Parameters.AddWithValue("$pdf", pdfId);
        cmd.Parameters.AddWithValue("$chunk", chunkId);
        return cmd.ExecuteScalar() is not null;
    }

    private static string Hash(string text) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(text)));
}
