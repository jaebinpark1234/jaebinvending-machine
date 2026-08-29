# Telegram Game Shop

게임 아이템·디지털 상품을 **Telegram Stars(⭐)** 로 판매하는 Mini App과 봇 서버입니다.
외부 카드번호를 받거나 Stripe를 텔레그램 안에서 열지 않습니다. 디지털 상품은 Telegram 정책상 Stars (`XTR`) 결제를 사용해야 합니다.

## 포함된 기능

- `/start`, `/catalog`: 텔레그램 안에서 상점 열기
- 상품 카탈로그, Stars 결제창, 구매 내역
- 서버 저장형 미니 게임: 에너지 기반 탐험, 코인 획득, 일일 보상
- Mini App `initData` 서버 검증 (클라이언트 Telegram ID를 신뢰하지 않음)
- `pre_checkout_query` 금액·상품·사용자 검증
- `successful_payment` 뒤 단 한 번만 주문 생성·재고 차감·지급 안내
- `/orders`, `/paysupport`
- SQLite 주문 저장소

## 0. 가장 먼저: 노출된 토큰 폐기

이전에 채팅에 붙여 넣은 토큰은 사용하지 마세요. `@BotFather`에서 `/revoke`로 봇을 선택해 폐기한 뒤, **새 토큰**을 만드세요. 토큰은 채팅에 보내지 말고 아래 `.env` 파일에만 넣습니다.

## 1. 설정

터미널에서 이 폴더로 이동한 뒤 `.env.example`을 복사해 `.env`를 만듭니다.

```sh
cd telegram_game_shop
cp .env.example .env
```

`.env`의 값을 채웁니다. 처음에는 `RUN_MODE=polling`, `STORE_MODE=preview`, `BOT_TOKEN`만 입력하면 됩니다.

```dotenv
BOT_TOKEN=BotFather에서_새로_발급한_토큰
RUN_MODE=polling
STORE_MODE=preview
APP_URL=https://shop.내도메인.com
TELEGRAM_WEBHOOK_SECRET=충분히_긴_랜덤_문자열
ADMIN_TELEGRAM_IDS=내_텔레그램_숫자ID
PORT=3000
```

`BOT_TOKEN`, `.env`, `shop.db`는 `.gitignore`에 포함되어 있어 올리면 안 됩니다.

### 가장 쉬운 첫 실행: 내 Mac에서 바로 봇 켜기

`.env`에서 `BOT_TOKEN=`의 오른쪽에 새 토큰을 붙여넣고 저장합니다. 그 뒤 다음 명령 하나를 실행합니다.

```sh
python3 app.py
```

실행 중인 동안 Telegram에서 봇에게 `/start`를 보내면 출시 준비 안내가 나타납니다. 프로그램을 닫거나 Mac을 끄면 봇도 멈춥니다. 이 모드에서는 예쁜 Mini App 화면 대신 버튼형 상점을 먼저 사용합니다.

게임과 실제 지급 상품이 완성된 뒤에만 `.env`의 `STORE_MODE=live`로 바꾸세요. 그 전에는 예시 상품으로 실제 Stars가 결제되지 않도록 `preview`가 안전합니다.

Mac에서는 [start_bot.command](start_bot.command)를 더블클릭해도 봇을 시작할 수 있습니다. 처음 한 번은 macOS가 실행을 막을 수 있으니, Finder에서 파일을 Control-클릭하고 **열기**를 누르세요.

## 2. 로컬 실행

Python 3.9 이상만 있으면 됩니다.

```sh
python3 app.py
```

로컬에서는 화면만 `http://127.0.0.1:3000`에서 볼 수 있습니다. 실제 Telegram Mini App과 webhook은 **공개 HTTPS 주소**가 필요합니다.

## 3. 예쁜 Mini App 화면을 위한 공개 HTTPS 배포

이 폴더를 Python 3.9+를 지원하는 서버에 올리고 `python3 app.py`를 실행하세요. 배포 환경변수에 `.env`의 값을 입력하고, `RUN_MODE=web`으로 바꾼 뒤 리버스 프록시/호스팅 서비스에서 이 앱의 포트로 연결합니다.

도메인 예시는 `https://shop.example.com`입니다. `.env`의 `APP_URL`을 이 값과 정확히 같게 맞춥니다.

### 초보자용 Render 배포

이 폴더에는 `Dockerfile`과 `render.yaml`이 포함되어 있습니다. GitHub에 이 폴더를 새 저장소로 올린 뒤 Render에서 **New + → Blueprint**로 저장소를 선택하면 서버 설정이 자동으로 만들어집니다. Render 환경변수에서 `BOT_TOKEN`만 입력하고 먼저 `STORE_MODE=preview`로 배포하세요. 배포가 끝나면 표시된 `onrender.com` 주소를 `APP_URL`에 넣고 재배포하면 됩니다.

무료 서버는 일정 시간 사용하지 않으면 잠들 수 있으며, SQLite 데이터는 영구 저장소가 아니므로 정식 운영 전에는 PostgreSQL 또는 영구 디스크로 이전해야 합니다.

## 4. Telegram 연결

1. `@BotFather` → `/mybots` → 봇 선택
2. **Bot Settings**에서 Menu Button 또는 Mini App 설정을 열어 `APP_URL`을 등록
3. 다음 명령에서 네 값으로 바꿔 webhook을 등록

```sh
curl -X POST "https://api.telegram.org/bot<BOT_TOKEN>/setWebhook" \
  -d "url=https://shop.example.com/telegram/webhook" \
  -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
```

4. Telegram에서 봇에게 `/start`를 보내 상점을 열고, Stars 테스트 환경 또는 실제 Stars로 결제를 확인

webhook이 연결됐는지 확인하는 명령입니다.

```sh
curl "https://api.telegram.org/bot<BOT_TOKEN>/getWebhookInfo"
```

## 5. 상품과 실제 지급 연결

처음 실행하면 `app.py`의 `initialize_database()`에 예시 상품 3개가 자동으로 추가됩니다. 상품명·가격·설명을 실제 상품으로 바꾸려면 첫 실행 전에 해당 목록을 수정하거나 SQLite DB의 `products` 테이블을 수정하세요.

게임 플레이 기록은 `player_state` 테이블에 Telegram 사용자 ID별로 저장됩니다. 탐험은 에너지 1을 사용해 5~12 코인을 지급하고, 에너지는 1분마다 1씩 최대 20까지 회복됩니다. 일일 보상은 UTC 기준 하루에 한 번 100 코인을 지급합니다.

가장 중요한 부분은 `fulfill_order()`입니다. 현재는 결제 완료 안내만 보냅니다. 이 부분에 아래 중 하나를 연결해야 자동 지급이 완성됩니다.

- 본인 게임 서버의 아이템 지급 API
- 사전에 준비한 쿠폰 코드 재고 DB
- 권한이 확인된 1회용 다운로드 링크

상품은 본인이 판매·배포 권한을 보유한 게임 아이템, 코드, 파일만 등록하세요. 성공 결제 이벤트를 받은 뒤에만 지급하고, 결제 전 단계에서는 절대로 상품을 주지 않습니다.

## 운영 전 체크

- `pre_checkout_query`에 10초 안에 응답하는지 확인
- `successful_payment.telegram_payment_charge_id`를 보관하는지 확인
- `/paysupport`에 실제 고객지원 연락처를 연결
- 환불 요청 처리 절차를 마련. Stars 환불에는 Bot API의 `refundStarPayment`를 사용
- 개인정보처리방침, 이용약관, 환불정책, 게임사의 판매 약관을 준비

## 참고

- [Telegram Stars 디지털 결제 공식 문서](https://core.telegram.org/bots/payments-stars)
- [Telegram Mini Apps 공식 문서](https://core.telegram.org/bots/webapps)
