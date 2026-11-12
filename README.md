# EIT_RAG
Proof of concept RAG system for checking StorkMind Storkagent. Developed for Experts in Transformative Teams course.

Process PDFs from the repository directory:

```sh
dotnet run -- data/storkmind output.json
```

Arguments are the input PDF file or folder, output JSON path, optional numeric chunk size
(default `1000`), optional numeric overlap (default `100`), and optional SQLite database path:

```sh
dotnet run -- data/storkmind output.json 1000 100 chunks.db
```

Do not include `processPdf.cs` after `--`; all arguments after `--` are passed to the program.
Quote paths containing spaces.

Re-running with the same PDFs and chunk settings reports chunks as **unchanged
(already indexed)**. These chunks are already in SQLite; no data is missing, and
existing embeddings are preserved. Changed chunks are updated automatically.

PDF indexing does not generate embeddings. To generate missing embeddings after
indexing, run the separate embedding step with the same database path:

```sh
uv run embed_chunks.py rag.db --model google/embeddinggemma-2
```


To run a query against the indexed PDFs, use the `query.py` script with the same database path and a query string:

```sh
uv run search.py rag.db "<your query here>"
```
