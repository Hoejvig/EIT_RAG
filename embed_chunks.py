"""
Embeds chunks that don't have an embedding yet (or were embedded with a
different model) and writes the vectors back to the SQLite database.

Setup:
    pip install sentence-transformers numpy

Usage:
    python embed_chunks.py rag.db
    python embed_chunks.py rag.db --model sentence-transformers/all-MiniLM-L6-v2
"""

import argparse
import sqlite3

import numpy as np
from sentence_transformers import SentenceTransformer


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("db", help="path to the SQLite database")
    parser.add_argument("--model", default="sentence-transformers/all-MiniLM-L6-v2")
    parser.add_argument("--fetch", type=int, default=256, help="rows loaded per round")
    parser.add_argument("--batch-size", type=int, default=32, help="encode batch size")
    parser.add_argument("--prefix", default="", help='text prepended to every chunk, e.g. "passage: " for e5 models')
    args = parser.parse_args()

    model = SentenceTransformer(args.model)
    print(f"Model: {args.model} (dim={model.get_sentence_embedding_dimension()}, "
          f"max_seq_length={model.max_seq_length} tokens)")

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA busy_timeout = 5000")  # wait instead of failing if C# holds a write lock

    total = 0
    while True:
        rows = conn.execute(
            """
            SELECT pdf_id, chunk_id, text, content_hash
            FROM chunks
            WHERE embedding IS NULL OR embedding_model != ?
            LIMIT ?
            """,
            (args.model, args.fetch),
        ).fetchall()

        if not rows:
            break

        texts = [args.prefix + text for _, _, text, _ in rows]
        vectors = model.encode(
            texts,
            batch_size=args.batch_size,
            normalize_embeddings=True,  # unit length -> dot product == cosine similarity
            convert_to_numpy=True,
            show_progress_bar=False,
        ).astype(np.float32)

        # Only write if the chunk is unchanged since we read it (content_hash check),
        # so a concurrent C# update can't be overwritten with a stale embedding.
        conn.executemany(
            """
            UPDATE chunks SET embedding = ?, embedding_model = ?
            WHERE pdf_id = ? AND chunk_id = ? AND content_hash = ?
            """,
            [
                (vec.tobytes(), args.model, pdf_id, chunk_id, content_hash)
                for vec, (pdf_id, chunk_id, _, content_hash) in zip(vectors, rows)
            ],
        )
        conn.commit()

        total += len(rows)
        print(f"Embedded {total} chunks so far...")

    print(f"Done. {total} chunks embedded.")
    conn.close()


if __name__ == "__main__":
    main()