import sys
from pathlib import Path
import chromadb
from chromadb.utils import embedding_functions
import os
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PERSIST_DIR = PROJECT_ROOT / "data" / "rag_index"
COLLECTION_NAME = os.getenv("RAG_COLLECTION", "startup_location_rag")

print(f"DB 경로 확인: {PERSIST_DIR}")

if not PERSIST_DIR.exists():
    print("DB 폴더가 없습니다. build_rag_index.py를 먼저 실행하세요.")
    sys.exit()
client = chromadb.PersistentClient(path=str(PERSIST_DIR))
print(f"DB 연결 성공. 컬렉션 '{COLLECTION_NAME}' 조회중...")

try:
    collection = client.get_collection(COLLECTION_NAME)
except Exception:
    print(f" 컬렉션 '{COLLECTION_NAME}'을 찾을 수 없습니다.")
    sys.exit()
count = collection.count()
print(f"총 데이터 개수: {count}개")

if count == 0:
    print("데이터가 0개입니다. PDF가 제대로 읽히지 않았습니다.")
    sys.exit()
print("\n[데이터 샘플 확인 (상위 2개)]")
data = collection.get(limit=2)
for i, doc in enumerate(data['documents']):
    print(f"\n---[문서 {i+1}] ---")
    print(doc[:200] + "...(생략)")
    print(f"->출처 : {data['metadatas'][i]}")
query = "상가건물 임대차보호법"
print(f"\n[검색테스트: '{query}']")
results = collection.query(
    query_texts=[query],
    n_results = 3

)
if not results['documents'][0]:
    print("검색 결과가 없습니다!")
else:
    for i, doc in enumerate(results['documents'][0]):
        dist = results['distances'][0][i]
        print(f"\n--- [검색결과 {i+1} (거리 : {dist:.4f})]")
        print(doc[:150] + "...")