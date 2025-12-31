"""Local RAG index loader/searcher (Chroma + SentenceTransformers)."""

import os
from pathlib import Path
from typing import List, Dict, Any, Tuple

import chromadb
from chromadb.utils import embedding_functions

from dotenv import load_dotenv
load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PERSIST_DIR = PROJECT_ROOT / "data" / "rag_index"
COLLECTION_NAME = os.getenv("RAG_COLLECTION", "startup_location_rag")
EMBED_MODEL = os.getenv(
    "RAG_EMBED_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)


class RagIndex:
    def __init__(self):
        self.client = chromadb.PersistentClient(path=str(PERSIST_DIR))
        self.emb_fn = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=EMBED_MODEL)
        self.collection = self.client.get_or_create_collection(
            name=COLLECTION_NAME,
            embedding_function=self.emb_fn,
            metadata={"hnsw:space": "cosine"},
        )
        count = self.collection.count()
        print(f"[RAG Init] ✅ Total Documents Loaded: {count}")
        if count == 0:
            print("⚠️ [경고] 데이터가 0개입니다! build_rag_index.py가 올바른 위치에 데이터를 생성했는지 확인하세요.")

    def search(self, query: str, k: int = 6) -> Tuple[str, List[Dict[str, Any]]]:
        """Return (context_text, refs). refs include source/page/id."""
        res = self.collection.query(
            query_texts=[query],
            n_results=k,
            include=["documents", "metadatas", "distances"],
        )
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        ids = (res.get("ids") or [[]])[0]

        refs = []
        blocks = []
        for i, (doc, meta, _id) in enumerate(zip(docs, metas, ids), start=1):
            source = (meta or {}).get("source", "")
            page = (meta or {}).get("page", "")
            tag = f"DOC{i}"
            blocks.append(f"[{tag}] {source} p.{page}\n{doc}")
            refs.append({"tag": tag, "source": source, "page": page, "id": _id})

        return "\n\n".join(blocks).strip(), refs
