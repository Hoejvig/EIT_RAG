import argparse
import sqlite3
import numpy as np
from sentence_transformers import SentenceTransformer

parser = argparse.ArgumentParser(description='Process PDF files and index them into a database.')
parser.add_argument('db')
parser.add_argument('query')
parser.add_argument('--top', type=int, default=3)

args = parser.parse_args()

conn = sqlite3.connect(args.db)

model_name = conn.execute("SELECT embedding_model FROM chunks LIMIT 1").fetchone()

model = SentenceTransformer(model_name[0])

query_embedding = model.encode(args.query, normalize_embeddings=True)

list_of_results = []
search_results = conn.execute("SELECT pdf_id, chunk_id, embedding FROM chunks").fetchall()
for result in search_results:
    pdf_id, chunk_id, embedding = result
    embedding_vector = np.frombuffer(embedding, dtype=np.float32)
    similarity = np.dot(query_embedding, embedding_vector)
    list_of_results.append((pdf_id, chunk_id, similarity))

# der skal ranking af similarity så kun top 3 bliver printet
# GUFF model til at lave format, så man kan bruge 4-bit præcision til at gemme embeddings i databasen, så det fylder mindre.
# ollama (quinn) hoster model.

list_of_results.sort(key=lambda x: x[2], reverse=True)
for pdf_id, chunk_id, similarity in list_of_results[:args.top]:
    print(f"PDF ID: {pdf_id}, Chunk ID: {chunk_id}, Similarity: {similarity:.4f}")
