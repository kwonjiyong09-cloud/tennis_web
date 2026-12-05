# 용인 테니스장 빈자리 모아보기

`publicsports.yongin.go.kr`(용인시 공공체육시설 예약시스템)에 직접 연동하여 **여러 날짜 · 여러 테니스장/코트(49면) · 여러 시간대(2시간 단위)**의 실시간 빈자리를 한눈에 비교할 수 있는 경량 Python 웹앱입니다.

- **외부 패키지 0개**: Python 3.12 표준 라이브러리만 사용 (`pip install` 불필요, 초고속 Cloud Run 콜드 스타트)
- **용인시 49개 코트 내장**: `수지구 10` · `기흥구 19` · `처인구 20` (무료 구장 `배수지공원 다목적구장` 포함) + 자동 수집 지원
- **PC(`/`) + 모바일(`/m`) UI 동시 제공** (당월 전체 달력, 일~토 기준)
- **실시간 빈자리 직접 조회**: `POST selectRegistTimeByChosenDateFcltyRceptResveApply.do`
- **Cloud Run 최소 비용 구조**: `min-instances=0`, 요청 시에만 CPU 할당 (무료 티어 친화적)

---

## 1. 로컬 실행

```bash
python3 server.py
```

- PC 버전: `http://localhost:8080/`
- 모바일 버전: `http://localhost:8080/m`
- 헬스 체크: `http://localhost:8080/api/health`

### 환경 변수 / 실행 옵션

| 환경 변수 | CLI 옵션 | 기본값 | 설명 |
|---|---|---|---|
| `PORT` | `--port` | `8080` | 바인딩 포트 (Cloud Run 자동 주입) |
| `YONGIN_WORKERS` | `--workers` | `4` | 용인시 서버 동시 요청 수 (`1..6`) |
| `YONGIN_CACHE_TTL` | `--cache-ttl` | `45` | `(날짜, 코트)`별 캐시 유지 시간(초) |
| `YONGIN_FEEDBACK_WEBHOOK_URL` | `--feedback-webhook-url` | _(비어 있음)_ | 설정 시 사용자 피드백(`POST /api/feedback`)을 Discord 또는 Slack 웹훅으로 실시간 전달 |
| `YONGIN_DATA_DIR` | `--data-dir` | 앱 경로 (`/app/data` in Docker) | 런타임 파일 저장 디렉터리 |
| `YONGIN_NO_AUTO_DISCOVER` | `--no-auto-discover` | `false` | 시작 시 전체 코트 자동 수집 건너뛰기 |

---

## 2. Google Cloud Run 서울 리전(`asia-northeast3`) 배포

### 방법 A: Cloud Run 콘솔에서 GitHub 자동 배포 연결

1. [Google Cloud Console → Cloud Run](https://console.cloud.google.com/run) → **서비스 만들기**
2. GitHub 저장소 연결 (`^main$`, 빌드 유형: **Dockerfile**, `/Dockerfile`)
3. 리전 **`asia-northeast3` (서울)**, **공개 액세스 허용**, 최소 인스턴스 **`0`**, 최대 인스턴스 **`1`**, 메모리 **`256 MiB`**

### 방법 B: `./deploy.sh` 실행

```bash
./deploy.sh
```

---

## 3. 사용자 피드백 확인하기 (`POST /api/feedback`)

PC(`/`) 및 모바일(`/m`) 페이지 하단의 **의견 보내기** 버튼을 통해 접수된 피드백은 **Google Cloud Logging**에 구조화 JSON(`jsonPayload.type="user_feedback"`)으로 자동 저장됩니다.

1. **Google Cloud Console → Logging → 로그 탐색기(Logs Explorer)** 이동
2. 아래 쿼리로 필터링:
   ```text
   resource.type="cloud_run_revision"
   resource.labels.service_name="yongin-tennis"
   "user_feedback"
   ```
3. *(선택)* 실시간 알림을 받으려면 Cloud Run 서비스 환경 변수에 **`YONGIN_FEEDBACK_WEBHOOK_URL`**(Discord 또는 Slack 웹훅 URL)을 추가하세요.

---

## 4. 단위 테스트

```bash
python3 -m unittest discover -p 'test_*.py' -v
```

---

## 파일 구성

- `yongin_client.py`: `publicsports.yongin.go.kr` 직접 호출 클라이언트, 49개 코트 카탈로그, HTML/JSON 파서, TTL 캐시
- `server.py`: 표준 라이브러리 `ThreadingHTTPServer` 기반 API 및 정적 파일 서버 (`/` · `/m` · `POST /api/feedback`, `SIGTERM` 정상 종료 지원)
- `static/`: PC 대시보드(`index.html`, `styles.css`, `app.js`), 모바일(`mobile.html`, `mobile.css`, `mobile.js`), 피드백 위젯(`feedback_widget.js`, `feedback_widget.css`), 파비콘(`favicon.svg`)
- `Dockerfile`, `.dockerignore`: 비루트 사용자 기반 경량 Python 3.12 Cloud Run 컨테이너 설정
- `deploy.sh`: Cloud Run (`min-instances=0`, `asia-northeast3`) 배포 스크립트
- `test_yongin_client.py`: 단위 및 통합 테스트
