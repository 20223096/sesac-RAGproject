"""Build a local RAG index from data/rag_docs.

Run once (or whenever docs change):
  python scripts/build_rag_index.py

It creates a persistent Chroma index under data/rag_index/.
"""

import os
import re
import hashlib
from pathlib import Path

import chromadb
from chromadb.utils import embedding_functions
from pypdf import PdfReader


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOC_DIR = PROJECT_ROOT / "data" / "rag_docs"
PERSIST_DIR = PROJECT_ROOT / "data" / "rag_index"
COLLECTION_NAME = os.getenv("RAG_COLLECTION", "startup_location_rag")
EMBED_MODEL = os.getenv(
    "RAG_EMBED_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
# EMBED_MODEL: 문자를 숫자로 변환해주는 '번역기' 모델을 지정합니다.

# paraphrase-multilingual...: 한국어를 포함한 다국어 처리에 강한 모델입니다. 이 모델이 텍스트를 읽고 그 의미를 384개의 숫자로 된 좌표(Vector)로 바꿔줍니다.

def _clean(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def chunk_text(text: str, chunk_size: int = 900, overlap: int = 150):
    """Simple character-based chunking with overlap."""
    if not text:
        return []
    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(n, start + chunk_size)
        chunk = text[start:end]
        chunks.append(chunk)
        if end == n:
            break
        start = max(0, end - overlap)
    return chunks


def make_id(source: str, page: int, chunk_i: int, content: str) -> str:
    h = hashlib.sha1((source + str(page) + str(chunk_i) + content[:200]).encode("utf-8")).hexdigest()[:16]
    return f"{Path(source).name}::p{page}::c{chunk_i}::{h}"


def ingest_pdf(collection, pdf_path: Path):
    reader = PdfReader(str(pdf_path))
    added = 0
    for p_idx, page in enumerate(reader.pages, start=1):
        raw = page.extract_text() or ""
        text = _clean(raw)
        if len(text) < 40:
            continue
        chunks = chunk_text(text)
        ids, docs, metas = [], [], []
        for i, ch in enumerate(chunks):
            _id = make_id(str(pdf_path), p_idx, i, ch)
            ids.append(_id)
            docs.append(ch)
            metas.append({"source": pdf_path.name, "page": p_idx})
        if ids:
            collection.upsert(ids=ids, documents=docs, metadatas=metas)
            added += len(ids)
    return added


def main():
    if not DOC_DIR.exists():
        raise RuntimeError(f"docs folder not found: {DOC_DIR}")

    PERSIST_DIR.mkdir(parents=True, exist_ok=True)

    client = chromadb.PersistentClient(path=str(PERSIST_DIR))
    emb_fn = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=EMBED_MODEL)
    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=emb_fn,
        metadata={"hnsw:space": "cosine"},
    )

    pdfs = sorted(DOC_DIR.glob("*.pdf"))
    if not pdfs:
        print(f"[WARN] No PDFs found in {DOC_DIR}")

    total_added = 0
    for pdf in pdfs:
        added = ingest_pdf(collection, pdf)
        total_added += added
        print(f"[OK] ingested {pdf.name}: +{added} chunks")

    print(f"\n[OK] RAG index ready: {PERSIST_DIR} / collection={COLLECTION_NAME} / total_added={total_added}")


if __name__ == "__main__":
    main()
