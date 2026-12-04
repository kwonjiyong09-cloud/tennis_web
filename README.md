# 용인 테니스장 빈자리 모아보기

`publicsports.yongin.go.kr`(용인시 공공체육시설 예약시스템)에 직접 연동하여 **여러 날짜 · 여러 테니스장/코트(49면) · 여러 시간대(2시간 단위)**의 실시간 빈자리를 한눈에 비교하고, 새 빈자리 발생 시 브라우저 알림을 받을 수 있는 경량 Python 웹앱입니다.

- **외부 패키지 0개**: Python 3.12 표준 라이브러리만 사용 (`pip install` 불필요, 초고속 Cloud Run 콜드 스타트)
- **용인시 49개 코트 내장**: `수지구 10` · `기흥구 19` · `처인구 20` (무료 구장 `배수지공원 다목적구장` 포함) + 자동 수집 지원
- **PC(`/`) + 모바일(`/m`) UI 동시 제공**
- **실시간 빈자리 직접 조회**: `POST selectRegistTimeByChosenDateFcltyRceptResveApply.do`
- **Cloud Run 최소 비용 알림 구조 (`min-instances=0` + Cloud Scheduler)**:
  - 서버 내부 백그라운드 `while`/`sleep` 루프 제거
  - **Cloud Scheduler(월 3개 작업 무료)**가 10분마다 `POST /check-alerts` 호출
  - **야간 `00:10 ~ 06:00` KST 자동 중단** (스케줄러 + 서버 양쪽에서 이중 차단, 야간 Cloud Run 호출 0건)

---

## 1. 로컬 실행

```bash
python3 server.py
```

- PC 버전: `http://localhost:8080/`
- 모바일 버전: `http://localhost:8080/m`
- 헬스 체크: `http://localhost:8080/api/health`
- 스케줄러 알림 체크 엔드포인트: `POST http://localhost:8080/check-alerts`

### 환경 변수 / 실행 옵션

| 환경 변수 | CLI 옵션 | 기본값 | 설명 |
|---|---|---|---|
| `PORT` | `--port` | `8080` | 바인딩 포트 (Cloud Run 자동 주입) |
| `YONGIN_WORKERS` | `--workers` | `4` | 용인시 서버 동시 요청 수 (`1..6`) |
| `YONGIN_CACHE_TTL` | `--cache-ttl` | `45` | `(날짜, 코트)`별 캐시 유지 시간(초) |
| `YONGIN_ALERT_POLL_INTERVAL` | `--alert-poll-interval` | `600` | UI 표시용 알림 확인 주기(초, 기본 10분) |
| `YONGIN_SCHEDULER_TOKEN` | `--scheduler-token` | _(비어 있음)_ | 설정 시 `POST /check-alerts`에 `X-Scheduler-Token` 또는 `Authorization: Bearer` 필수 |
| `YONGIN_FEEDBACK_WEBHOOK_URL` | `--feedback-webhook-url` | _(비어 있음)_ | 설정 시 사용자 피드백(`POST /api/feedback`)을 Discord 또는 Slack 웹훅으로 실시간 전달 |
| `YONGIN_DATA_DIR` | `--data-dir` | 앱 경로 (`/app/data` in Docker) | 런타임 상태 파일 저장 디렉터리 |
| `YONGIN_NO_AUTO_DISCOVER` | `--no-auto-discover` | `false` | 시작 시 전체 코트 자동 수집 건너뛰기 |

---

## 2. GitHub에 업로드하기

1. GitHub에서 새 저장소(예: `yongin-tennis-web`)를 생성합니다. (README/gitignore는 비워 두고 생성)
2. 아래 명령으로 푸시합니다.

```bash
git remote add origin https://github.com/<YOUR_GITHUB_ID>/<YOUR_REPO_NAME>.git
git branch -M main
git push -u origin main
```

푸시하면 `.github/workflows/ci.yml`이 자동으로 단위 테스트를 실행합니다.

---

## 3. Google Cloud Run 서울 리전(`asia-northeast3`) 최소 비용 배포

### Step 1. Cloud Run 배포 (`min-instances=0`, `max-instances=1`)

#### 방법 A: Cloud Run 콘솔에서 GitHub 자동 배포 연결 (추천)

1. [Google Cloud Console → Cloud Run](https://console.cloud.google.com/run) → **서비스 만들기(Create service)** 클릭
2. **소스 저장소에서 지속적으로 새 버전 배포(Continuously deploy from a repository)** → GitHub 저장소 연결
   - 분기(Branch): `^main$`
   - 빌드 유형(Build type): **Dockerfile** (`/Dockerfile`)
3. 서비스 설정:
   - 서비스 이름: `yongin-tennis`
   - 리전: **`asia-northeast3` (서울)**
   - 인증: **인증되지 않은 호출 허용(Allow unauthenticated invocations)**
   - 최소 인스턴스 수: **`0`**, 최대 인스턴스 수: **`1`**
   - CPU 할당: **요청 처리 중에만 CPU 할당** (기본값, 최소 비용)
   - 메모리: `256 MiB`
   - (선택) 환경 변수: `YONGIN_SCHEDULER_TOKEN=<임의의 비밀 문자열>`
4. **만들기(Create)** 클릭

#### 방법 B: `gcloud` CLI / `./deploy.sh`

```bash
# Cloud Run 배포 (min-instances=0, max-instances=1)
./deploy.sh

# Cloud Run 배포 + Cloud Scheduler 작업까지 한 번에 등록
./deploy.sh --setup-scheduler

# (선택) /check-alerts 보안 토큰까지 함께 적용
./deploy.sh --setup-scheduler --scheduler-token="<SECRET_TOKEN>"
```

---

### Step 2. Cloud Scheduler 10분 주기 설정 (`00:10~06:00` KST 중단)

Cloud Scheduler는 결제 계정당 **월 3개 작업까지 무료**입니다. 아래 2개 작업(또는 1번 작업만)을 등록하면 `06:00 ~ 00:00` 동안 10분마다 `POST /check-alerts`를 호출하고, **`00:10 ~ 05:59` KST에는 호출 자체가 발생하지 않습니다.** (또한 서버 코드에서도 `00:10 ~ 06:00` KST 요청은 외부 조회 없이 즉시 스킵합니다.)

```bash
# 1) 06:00 ~ 23:50 매 10분 실행 (Asia/Seoul)
gcloud scheduler jobs create http yongin-tennis-alert-day \
  --location asia-northeast3 \
  --schedule "*/10 6-23 * * *" \
  --time-zone "Asia/Seoul" \
  --uri "https://<YOUR_CLOUD_RUN_URL>/check-alerts" \
  --http-method POST

# 2) (선택) 자정 00:00 1회 실행 후 00:10~06:00 중단
gcloud scheduler jobs create http yongin-tennis-alert-midnight \
  --location asia-northeast3 \
  --schedule "0 0 * * *" \
  --time-zone "Asia/Seoul" \
  --uri "https://<YOUR_CLOUD_RUN_URL>/check-alerts" \
  --http-method POST
```

> `YONGIN_SCHEDULER_TOKEN`을 설정한 경우 위 명령에 `--headers="X-Scheduler-Token=<SECRET_TOKEN>"`을 추가하세요.

> 참고: `min-instances=0` 환경에서는 컨테이너가 유휴 종료 후 재시작될 때 로컬 파일(`/app/data/alerts_state.json`)이 초기화될 수 있습니다. 영구 보관이 필요해지면 추후 Firestore 또는 Cloud Storage로 교체할 수 있습니다.

---

## 4. 사용자 피드백 확인하기 (`POST /api/feedback`)

PC(`/`) 상단 **의견 보내기** 및 모바일(`/m`) 상단 **의견** 버튼을 통해 접수된 피드백은 Cloud Run이 `0`으로 축소되어도 유실되지 않도록 **Google Cloud Logging**에 구조화 JSON(`jsonPayload.type="user_feedback"`)으로 자동 저장됩니다.

1. **Google Cloud Console → Logging → 로그 탐색기(Logs Explorer)** 이동
2. 아래 쿼리로 필터링:
   ```text
   resource.type="cloud_run_revision"
   jsonPayload.type="user_feedback"
   ```
3. *(선택)* 실시간 알림을 받으려면 Cloud Run 서비스 환경 변수에 **`YONGIN_FEEDBACK_WEBHOOK_URL`**(Discord 또는 Slack 웹훅 URL)을 추가하면 새 피드백이 접수될 때마다 즉시 메시지를 받을 수 있습니다.

---

## 5. 단위 테스트

```bash
python3 -m unittest discover -p 'test_*.py' -v
```

---

## 파일 구성

- `yongin_client.py`: `publicsports.yongin.go.kr` 직접 호출 클라이언트, 49개 코트 카탈로그, HTML/JSON 파서, TTL 캐시
- `alert_manager.py`: 요청 기반 빈자리 감시(`BOOKED → AVAILABLE` 신규 전환 감지, 백그라운드 루프 없음, `00:10~06:00` KST 중단)
- `server.py`: 표준 라이브러리 `ThreadingHTTPServer` 기반 API 및 정적 파일 서버 (`/` · `/m` · `POST /check-alerts`, `SIGTERM` 정상 종료 지원)
- `static/`: PC 대시보드(`index.html`, `styles.css`, `app.js`), 모바일(`mobile.html`, `mobile.css`, `mobile.js`), 알림 위젯(`alerts_widget.js`, `alerts_widget.css`), 파비콘(`favicon.svg`)
- `Dockerfile`, `.dockerignore`: 비루트 사용자 기반 경량 Python 3.12 Cloud Run 컨테이너 설정
- `deploy.sh`: Cloud Run (`min-instances=0`, `asia-northeast3`) + Cloud Scheduler 배포 스크립트
- `.github/workflows/ci.yml`: GitHub Actions 자동 단위 테스트 워크플로
- `test_yongin_client.py`: 단위 및 통합 테스트
