import os
from fastapi.responses import HTMLResponse

@app.get("/kakao_key_check", response_class=HTMLResponse)
def kakao_key_check():
    kakao_key = (os.getenv("KAKAO_JS_KEY") or "").strip()

    # 키가 없으면 여기서 바로 종료
    if not kakao_key:
        return HTMLResponse("""
        <h2>KAKAO_JS_KEY가 비어있습니다.</h2>
        <p>uvicorn 실행 터미널에 환경변수가 들어갔는지 확인하세요.</p>
        """, status_code=500)

    html = f"""
<!doctype html>
<html>
<head>
  <meta charset="utf-8"/>
  <meta name="referrer" content="origin" />
  <title>Kakao Key Check</title>
  <style>
    body {{ font-family: system-ui; padding: 16px; }}
    #map {{ width: 100%; height: 420px; background: #111; border-radius: 12px; }}
    #log {{ margin-top: 12px; padding: 10px; background: #f6f6f6; border-radius: 10px; white-space: pre-wrap; }}
  </style>
</head>
<body>
  <h2>✅ Kakao JS Key Check</h2>
  <div>현재 origin: <b id="origin"></b></div>
  <div>키 길이(노출X): <b>{len(kakao_key)}</b></div>
  <div id="map"></div>
  <div id="log">loading...</div>

  <script>
    const log = (m) => {{
      document.getElementById("log").textContent = m;
      console.log(m);
    }};
    document.getElementById("origin").textContent = location.origin;
  </script>

  <!-- ✅ 카카오 SDK 로드 -->
  <script
    src="https://dapi.kakao.com/v2/maps/sdk.js?appkey={kakao_key}&autoload=false"
    onerror="log('❌ SDK 로딩 실패: 도메인/키/네트워크 문제')">
  </script>

  <script>
    try {{
      if (!window.kakao || !kakao.maps || !kakao.maps.load) {{
        log("❌ window.kakao 없음 (SDK가 막혔거나 401/ORB일 가능성)");
      }} else {{
        kakao.maps.load(function() {{
          log("✅ SDK 로딩 성공! 지도 초기화 중...");
          const map = new kakao.maps.Map(document.getElementById("map"), {{
            center: new kakao.maps.LatLng(37.5665, 126.9780),
            level: 5
          }});
          new kakao.maps.Marker({{ position: map.getCenter() }}).setMap(map);
          log("🎉 지도 표시 성공! (키/도메인 OK)");
        }});
      }}
    }} catch(e) {{
      log("❌ 예외: " + e.toString());
    }}
  </script>
</body>
</html>
"""
    return HTMLResponse(html)
