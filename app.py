#!/usr/bin/env python3
"""Telegram Stars 디지털 상품 상점.

외부 라이브러리 없이 Mini App, webhook, 상품목록, 주문 SQLite DB를 제공합니다.
실제 상품 지급 로직은 fulfill_order()에 연결합니다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl, urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
# Render's browser upload keeps web assets at the repository root, while local
# development keeps them in web/. Support both layouts.
STATIC_DIR = ROOT / "web" if (ROOT / "web").is_dir() else ROOT
DATABASE_PATH = ROOT / "shop.db"


def load_dotenv(path: Path) -> None:
    """작은 .env 로더. 이미 설정된 환경변수는 덮어쓰지 않는다."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    bot_token: str
    run_mode: str
    store_mode: str
    app_url: str
    webhook_secret: str
    admin_ids: set[int]
    port: int


def settings() -> Settings:
    raw_ids = os.environ.get("ADMIN_TELEGRAM_IDS", "")
    ids = {
        int(value.strip())
        for value in raw_ids.split(",")
        if value.strip().isdigit()
    }
    return Settings(
        bot_token=os.environ.get("BOT_TOKEN", "").strip(),
        run_mode=os.environ.get("RUN_MODE", "web").strip().lower(),
        store_mode=os.environ.get("STORE_MODE", "preview").strip().lower(),
        app_url=os.environ.get("APP_URL", "").strip().rstrip("/"),
        webhook_secret=os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip(),
        admin_ids=ids,
        port=int(os.environ.get("PORT", "3000")),
    )


CFG = settings()


def database() -> sqlite3.Connection:
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize_database() -> None:
    with database() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                price_stars INTEGER NOT NULL CHECK(price_stars > 0),
                stock INTEGER,
                delivery_note TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS payment_sessions (
                id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL REFERENCES products(id),
                telegram_user_id INTEGER NOT NULL,
                price_stars INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
            );

            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                payment_session_id TEXT NOT NULL UNIQUE REFERENCES payment_sessions(id),
                telegram_user_id INTEGER NOT NULL,
                product_id TEXT NOT NULL REFERENCES products(id),
                product_title TEXT NOT NULL,
                price_stars INTEGER NOT NULL,
                telegram_payment_charge_id TEXT NOT NULL UNIQUE,
                delivery_message TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS player_state (
                telegram_user_id INTEGER PRIMARY KEY,
                coins INTEGER NOT NULL DEFAULT 0 CHECK(coins >= 0),
                energy INTEGER NOT NULL DEFAULT 20 CHECK(energy >= 0),
                max_energy INTEGER NOT NULL DEFAULT 20 CHECK(max_energy > 0),
                last_energy_at INTEGER NOT NULL,
                total_actions INTEGER NOT NULL DEFAULT 0 CHECK(total_actions >= 0),
                last_daily_claim TEXT,
                xp INTEGER NOT NULL DEFAULT 0 CHECK(xp >= 0),
                level INTEGER NOT NULL DEFAULT 1 CHECK(level > 0),
                victories INTEGER NOT NULL DEFAULT 0 CHECK(victories >= 0)
            );
            """
        )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(player_state)")}
        if "xp" not in columns:
            conn.execute("ALTER TABLE player_state ADD COLUMN xp INTEGER NOT NULL DEFAULT 0")
        if "level" not in columns:
            conn.execute("ALTER TABLE player_state ADD COLUMN level INTEGER NOT NULL DEFAULT 1")
        if "victories" not in columns:
            conn.execute("ALTER TABLE player_state ADD COLUMN victories INTEGER NOT NULL DEFAULT 0")
        product_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        if product_count == 0:
            # 예시 상품입니다. 실제 판매 상품과 Stars 가격으로 바꾸세요.
            conn.executemany(
                """
                INSERT INTO products
                (id, title, description, price_stars, stock, delivery_note, active)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                """,
                [
                    (
                        "season-pass-30",
                        "시즌 패스 · 30일",
                        "30일 동안 프리미엄 콘텐츠와 보상을 이용합니다.",
                        220,
                        None,
                        "결제가 확인되었습니다. 시즌 패스 지급은 게임 계정 연동 후 자동 처리됩니다.",
                    ),
                    (
                        "gem-pack-1000",
                        "젬 팩 · 1,000",
                        "게임 내에서 쓸 수 있는 디지털 젬 1,000개입니다.",
                        120,
                        100,
                        "결제가 확인되었습니다. 젬 지급은 게임 계정 연동 후 자동 처리됩니다.",
                    ),
                    (
                        "pro-guide",
                        "프로 공략집 PDF",
                        "다운로드 가능한 디지털 공략집 최신판입니다.",
                        80,
                        None,
                        "결제가 확인되었습니다. 관리자에게 PDF 다운로드 권한을 요청하세요.",
                    ),
                ],
            )


def telegram_api(method: str, payload: dict[str, Any], timeout: int = 10) -> dict[str, Any]:
    if not CFG.bot_token or CFG.bot_token == "PASTE_A_NEW_TOKEN_HERE":
        raise RuntimeError("BOT_TOKEN이 .env에 설정되지 않았습니다.")
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{CFG.bot_token}/{method}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except Exception as error:
        raise RuntimeError(f"Telegram API 연결 실패: {error}") from error
    if not result.get("ok"):
        raise RuntimeError(result.get("description", "Telegram API 요청이 실패했습니다."))
    return result["result"]


def verify_init_data(init_data: str) -> dict[str, Any]:
    """Telegram Mini App initData HMAC 검증. 클라이언트 user 정보는 신뢰하지 않는다."""
    if not init_data:
        raise PermissionError("텔레그램 앱에서 상점을 열어 주세요.")
    values = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = values.pop("hash", "")
    if not received_hash or not CFG.bot_token:
        raise PermissionError("인증 설정이 올바르지 않습니다.")
    auth_date = int(values.get("auth_date", "0") or 0)
    if auth_date < int(time.time()) - 86400:
        raise PermissionError("로그인 시간이 만료되었습니다. 상점을 다시 열어 주세요.")
    data_check_string = "\n".join(f"{key}={values[key]}" for key in sorted(values))
    secret_key = hmac.new(
        b"WebAppData", CFG.bot_token.encode("utf-8"), hashlib.sha256
    ).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(calculated_hash, received_hash):
        raise PermissionError("텔레그램 사용자 확인에 실패했습니다.")
    try:
        user = json.loads(values["user"])
        user["id"] = int(user["id"])
        return user
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as error:
        raise PermissionError("텔레그램 사용자 정보가 올바르지 않습니다.") from error


def list_products() -> list[dict[str, Any]]:
    if CFG.store_mode != "live":
        return []
    with database() as conn:
        rows = conn.execute(
            """
            SELECT id, title, description, price_stars, stock
            FROM products
            WHERE active = 1 AND (stock IS NULL OR stock > 0)
            ORDER BY rowid
            """
        ).fetchall()
    return [dict(row) for row in rows]


def utc_day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _regenerate_energy(state: sqlite3.Row) -> tuple[int, int]:
    now = int(time.time())
    elapsed = max(0, now - state["last_energy_at"])
    regenerated = min(
        state["max_energy"],
        state["energy"] + elapsed // 60,
    )
    last_energy_at = now if regenerated == state["max_energy"] else state["last_energy_at"] + (elapsed // 60) * 60
    return regenerated, last_energy_at


def get_game_state(user_id: int) -> dict[str, Any]:
    now = int(time.time())
    with database() as conn:
        state = conn.execute(
            "SELECT * FROM player_state WHERE telegram_user_id = ?", (user_id,)
        ).fetchone()
        if not state:
            conn.execute(
                """
                INSERT INTO player_state
                (telegram_user_id, coins, energy, max_energy, last_energy_at)
                VALUES (?, 0, 20, 20, ?)
                """,
                (user_id, now),
            )
            state = conn.execute(
                "SELECT * FROM player_state WHERE telegram_user_id = ?", (user_id,)
            ).fetchone()
        energy, last_energy_at = _regenerate_energy(state)
        if energy != state["energy"] or last_energy_at != state["last_energy_at"]:
            conn.execute(
                """
                UPDATE player_state SET energy = ?, last_energy_at = ?
                WHERE telegram_user_id = ?
                """,
                (energy, last_energy_at, user_id),
            )
            state = conn.execute(
                "SELECT * FROM player_state WHERE telegram_user_id = ?", (user_id,)
            ).fetchone()
    return {
        "coins": state["coins"],
        "energy": state["energy"],
        "max_energy": state["max_energy"],
        "total_actions": state["total_actions"],
        "xp": state["xp"],
        "level": state["level"],
        "victories": state["victories"],
        "next_level_xp": state["level"] * 100,
        "daily_claimed": state["last_daily_claim"] == utc_day(),
        "energy_regen_seconds": 60,
    }


def play_game_action(user_id: int) -> dict[str, Any]:
    get_game_state(user_id)
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = conn.execute(
            "SELECT * FROM player_state WHERE telegram_user_id = ?", (user_id,)
        ).fetchone()
        energy, last_energy_at = _regenerate_energy(state)
        if energy < 1:
            raise ValueError("에너지가 부족합니다. 잠시 후 다시 시도해 주세요.")
        encounters = [
            ("슬라임 무리를 물리쳤습니다!", 8, 18),
            ("보물 상자를 발견했습니다!", 14, 12),
            ("고대 수호자와 전투에서 승리했습니다!", 24, 30),
        ]
        encounter, reward, earned_xp = encounters[secrets.randbelow(len(encounters))]
        xp = state["xp"] + earned_xp
        level = state["level"]
        max_energy = state["max_energy"]
        if xp >= level * 100:
            level += 1
            max_energy += 2
        conn.execute(
            """
            UPDATE player_state
            SET coins = coins + ?, energy = ?, max_energy = ?, last_energy_at = ?,
                total_actions = total_actions + 1, xp = ?, level = ?, victories = victories + 1
            WHERE telegram_user_id = ?
            """,
            (reward, min(max_energy, energy - 1), max_energy, last_energy_at, xp, level, user_id),
        )
    result = get_game_state(user_id)
    result["earned_coins"] = reward
    result["earned_xp"] = earned_xp
    result["encounter"] = encounter
    result["level_up"] = result["level"] > state["level"]
    return result


def claim_daily_reward(user_id: int) -> dict[str, Any]:
    today = utc_day()
    get_game_state(user_id)
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = conn.execute(
            "SELECT * FROM player_state WHERE telegram_user_id = ?", (user_id,)
        ).fetchone()
        if state["last_daily_claim"] == today:
            raise ValueError("오늘의 보상은 이미 받았습니다.")
        reward = 100
        conn.execute(
            """
            UPDATE player_state
            SET coins = coins + ?, last_daily_claim = ?
            WHERE telegram_user_id = ?
            """,
            (reward, today, user_id),
        )
    result = get_game_state(user_id)
    result["earned_coins"] = reward
    return result


def create_checkout(user_id: int, product_id: str) -> str:
    if CFG.store_mode != "live":
        raise ValueError("게임 출시 전이라 아직 결제를 받을 수 없습니다.")
    with database() as conn:
        product = conn.execute(
            """
            SELECT id, title, description, price_stars, stock
            FROM products
            WHERE id = ? AND active = 1
            """,
            (product_id,),
        ).fetchone()
        if not product or (product["stock"] is not None and product["stock"] <= 0):
            raise ValueError("판매 중인 상품이 아닙니다.")

        session_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO payment_sessions
            (id, product_id, telegram_user_id, price_stars, created_at, status)
            VALUES (?, ?, ?, ?, ?, 'pending')
            """,
            (session_id, product["id"], user_id, product["price_stars"], int(time.time())),
        )

    try:
        # 디지털 상품은 currency=XTR, provider_token은 빈 문자열이다.
        return telegram_api(
            "createInvoiceLink",
            {
                "title": product["title"],
                "description": product["description"],
                "payload": session_id,
                "provider_token": "",
                "currency": "XTR",
                "prices": [{"label": product["title"], "amount": product["price_stars"]}],
            },
        )
    except Exception:
        with database() as conn:
            conn.execute("DELETE FROM payment_sessions WHERE id = ?", (session_id,))
        raise


def create_chat_invoice(user_id: int, chat_id: int, product_id: str) -> None:
    """Mini App 주소가 없어도 실행할 수 있는 일반 봇용 Stars 인보이스."""
    if CFG.store_mode != "live":
        raise ValueError("게임 출시 전이라 아직 결제를 받을 수 없습니다.")
    with database() as conn:
        product = conn.execute(
            """
            SELECT id, title, description, price_stars, stock
            FROM products
            WHERE id = ? AND active = 1
            """,
            (product_id,),
        ).fetchone()
        if not product or (product["stock"] is not None and product["stock"] <= 0):
            raise ValueError("판매 중인 상품이 아닙니다.")
        session_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO payment_sessions
            (id, product_id, telegram_user_id, price_stars, created_at, status)
            VALUES (?, ?, ?, ?, ?, 'pending')
            """,
            (session_id, product["id"], user_id, product["price_stars"], int(time.time())),
        )
    try:
        telegram_api(
            "sendInvoice",
            {
                "chat_id": chat_id,
                "title": product["title"],
                "description": product["description"],
                "payload": session_id,
                "provider_token": "",
                "currency": "XTR",
                "prices": [{"label": product["title"], "amount": product["price_stars"]}],
            },
        )
    except Exception:
        with database() as conn:
            conn.execute("DELETE FROM payment_sessions WHERE id = ?", (session_id,))
        raise


def checkout_is_valid(payload: str, user_id: int, amount: int) -> bool:
    with database() as conn:
        session = conn.execute(
            "SELECT * FROM payment_sessions WHERE id = ?", (payload,)
        ).fetchone()
        if not session:
            return False
        if session["status"] != "pending" or session["telegram_user_id"] != user_id:
            return False
        if session["price_stars"] != amount:
            return False
        product = conn.execute(
            "SELECT stock, active FROM products WHERE id = ?", (session["product_id"],)
        ).fetchone()
        return bool(product and product["active"] and (product["stock"] is None or product["stock"] > 0))


def fulfill_order(payment: dict[str, Any], telegram_user_id: int) -> Optional[dict[str, Any]]:
    """성공 결제 한 번에 한 번만 상품을 지급한다.

    실제 게임 서버 API, 쿠폰 코드 풀, 안전한 다운로드 URL을 이 함수에 연결한다.
    절대로 pre_checkout_query 단계에서 상품을 지급하지 않는다.
    """
    session_id = payment.get("invoice_payload", "")
    charge_id = payment.get("telegram_payment_charge_id", "")
    amount = payment.get("total_amount")
    if not session_id or not charge_id or not isinstance(amount, int):
        return None

    with database() as conn:
        session = conn.execute(
            "SELECT * FROM payment_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if not session or session["telegram_user_id"] != telegram_user_id:
            return None
        if session["price_stars"] != amount:
            return None
        existing = conn.execute(
            "SELECT * FROM orders WHERE telegram_payment_charge_id = ?", (charge_id,)
        ).fetchone()
        if existing:
            return dict(existing)
        product = conn.execute(
            "SELECT * FROM products WHERE id = ?", (session["product_id"],)
        ).fetchone()
        if not product or not product["active"]:
            return None
        if product["stock"] is not None and product["stock"] <= 0:
            return None

        order_id = uuid.uuid4().hex[:10].upper()
        delivery_message = product["delivery_note"]
        conn.execute(
            """
            INSERT INTO orders
            (id, payment_session_id, telegram_user_id, product_id, product_title,
             price_stars, telegram_payment_charge_id, delivery_message, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                session_id,
                telegram_user_id,
                product["id"],
                product["title"],
                amount,
                charge_id,
                delivery_message,
                int(time.time()),
            ),
        )
        conn.execute(
            "UPDATE payment_sessions SET status = 'paid' WHERE id = ?", (session_id,)
        )
        if product["stock"] is not None:
            conn.execute(
                "UPDATE products SET stock = stock - 1 WHERE id = ?", (product["id"],)
            )
        return {
            "id": order_id,
            "product_title": product["title"],
            "delivery_message": delivery_message,
        }


def send_store_button(chat_id: int) -> None:
    if CFG.store_mode != "live":
        telegram_api(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "🎮 Gg012 게임에 오신 것을 환영합니다.\n아래 버튼으로 게임을 먼저 플레이해 보세요.\n\n상점 결제는 출시 준비가 끝난 뒤 활성화됩니다.",
                "reply_markup": {
                    "inline_keyboard": [
                        [{"text": "🎮 게임 열기", "web_app": {"url": CFG.app_url}}]
                    ]
                } if CFG.app_url and not CFG.app_url.endswith("example.com") else None,
            },
        )
        return
    products = list_products()
    keyboard: list[list[dict[str, Any]]] = []
    if CFG.app_url and not CFG.app_url.endswith("example.com"):
        keyboard.append([{"text": "✨ 예쁜 상점 화면 열기", "web_app": {"url": CFG.app_url}}])
    for product in products:
        keyboard.append(
            [
                {
                    "text": f"⭐ {product['title']} · {product['price_stars']} Stars",
                    "callback_data": f"buy:{product['id']}",
                }
            ]
        )
    if not keyboard:
        keyboard.append([{"text": "상품 준비 중", "callback_data": "catalog"}])
    telegram_api(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": "🎮 게임 디지털 상점에 오신 것을 환영합니다.\n아래에서 상품을 고르고 Telegram Stars로 안전하게 결제하세요.",
            "reply_markup": {"inline_keyboard": keyboard},
        },
    )


def handle_update(update: dict[str, Any]) -> None:
    query = update.get("pre_checkout_query")
    if query:
        valid = checkout_is_valid(
            query.get("invoice_payload", ""),
            int(query.get("from", {}).get("id", 0)),
            query.get("total_amount", 0),
        )
        payload: dict[str, Any] = {"pre_checkout_query_id": query["id"], "ok": valid}
        if not valid:
            payload["error_message"] = "이 주문을 처리할 수 없습니다. 상점을 다시 열어 주세요."
        telegram_api("answerPreCheckoutQuery", payload)
        return

    callback = update.get("callback_query")
    if callback:
        callback_id = callback.get("id")
        data = callback.get("data", "")
        user_id = int(callback.get("from", {}).get("id", 0))
        chat_id = callback.get("message", {}).get("chat", {}).get("id")
        if not callback_id or not chat_id:
            return
        if data.startswith("buy:"):
            try:
                create_chat_invoice(user_id, chat_id, data[4:])
                telegram_api("answerCallbackQuery", {"callback_query_id": callback_id})
            except (ValueError, RuntimeError) as error:
                telegram_api(
                    "answerCallbackQuery",
                    {"callback_query_id": callback_id, "text": str(error), "show_alert": True},
                )
        else:
            telegram_api("answerCallbackQuery", {"callback_query_id": callback_id})
        return

    message = update.get("message", {})
    successful_payment = message.get("successful_payment")
    if successful_payment:
        user_id = int(message.get("from", {}).get("id", 0))
        order = fulfill_order(successful_payment, user_id)
        if order:
            telegram_api(
                "sendMessage",
                {
                    "chat_id": message["chat"]["id"],
                    "text": f"✅ 주문 #{order['id']} 결제가 완료되었습니다.\n\n{order['product_title']}\n{order['delivery_message']}",
                },
            )
        return

    text = message.get("text", "")
    if not text.startswith("/"):
        return
    chat_id = message.get("chat", {}).get("id")
    command = text.split()[0].split("@", 1)[0].lower()
    if command in ("/start", "/catalog"):
        send_store_button(chat_id)
    elif command == "/orders":
        user_id = int(message.get("from", {}).get("id", 0))
        with database() as conn:
            rows = conn.execute(
                "SELECT id, product_title, price_stars FROM orders WHERE telegram_user_id = ? ORDER BY created_at DESC LIMIT 10",
                (user_id,),
            ).fetchall()
        reply = "구매 내역이 없습니다." if not rows else "내 구매 내역\n\n" + "\n".join(
            f"• #{row['id']}  {row['product_title']} · {row['price_stars']}⭐" for row in rows
        )
        telegram_api("sendMessage", {"chat_id": chat_id, "text": reply})
    elif command == "/paysupport":
        telegram_api(
            "sendMessage",
            {"chat_id": chat_id, "text": "결제·환불 문의는 관리자에게 주문 번호와 함께 보내 주세요."},
        )


def run_polling() -> None:
    """개발용/소규모 운영용: 공개 HTTPS 서버 없이 Bot API를 long polling 한다."""
    if not CFG.bot_token or CFG.bot_token == "PASTE_A_NEW_TOKEN_HERE":
        raise RuntimeError(".env의 BOT_TOKEN에 BotFather에서 새로 발급한 토큰을 넣어 주세요.")
    # polling과 webhook은 동시에 사용할 수 없으므로, polling 모드에서만 webhook을 해제한다.
    telegram_api("deleteWebhook", {"drop_pending_updates": False})
    offset: Optional[int] = None
    print("Polling mode started. Telegram에서 봇에게 /start 를 보내세요. 종료: Ctrl+C")
    while True:
        request: dict[str, Any] = {
            "timeout": 25,
            "allowed_updates": ["message", "callback_query", "pre_checkout_query"],
        }
        if offset is not None:
            request["offset"] = offset
        try:
            updates = telegram_api("getUpdates", request, timeout=35)
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    handle_update(update)
                except Exception as error:
                    print(f"Update {update.get('update_id')} error: {error}")
        except KeyboardInterrupt:
            print("Polling stopped.")
            return
        except Exception as error:
            print(f"Polling connection error: {error}")
            time.sleep(3)


def json_response(handler: BaseHTTPRequestHandler, status: int, data: dict[str, Any]) -> None:
    encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    handler.wfile.write(encoded)


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length > 100_000:
        raise ValueError("요청이 너무 큽니다.")
    try:
        return json.loads(handler.rfile.read(length).decode("utf-8")) if length else {}
    except json.JSONDecodeError as error:
        raise ValueError("JSON 형식이 올바르지 않습니다.") from error


def safe_static_path(path: str) -> Optional[Path]:
    relative = "index.html" if path in ("/", "") else path.lstrip("/")
    target = (STATIC_DIR / relative).resolve()
    if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
        return None
    return target if target.is_file() else None


class ShopHandler(BaseHTTPRequestHandler):
    server_version = "TelegramGameShop/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")

    def user(self) -> dict[str, Any]:
        return verify_init_data(self.headers.get("X-Telegram-Init-Data", ""))

    def serve_static(self) -> None:
        target = safe_static_path(urlparse(self.path).path)
        if not target:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
        }.get(target.suffix, "application/octet-stream")
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/api/products":
                json_response(self, 200, {"products": list_products()})
            elif path == "/api/profile":
                user = self.user()
                json_response(self, 200, {"user": {"id": user["id"], "first_name": user.get("first_name", "고객")}})
            elif path == "/api/game":
                user = self.user()
                json_response(self, 200, {"game": get_game_state(user["id"])})
            elif path == "/api/orders":
                user = self.user()
                with database() as conn:
                    rows = conn.execute(
                        "SELECT id, product_title, price_stars, delivery_message, created_at FROM orders WHERE telegram_user_id = ? ORDER BY created_at DESC",
                        (user["id"],),
                    ).fetchall()
                json_response(self, 200, {"orders": [dict(row) for row in rows]})
            else:
                self.serve_static()
        except PermissionError as error:
            json_response(self, 401, {"error": str(error)})
        except Exception as error:
            print(f"GET error: {error}")
            json_response(self, 500, {"error": "서버 오류가 발생했습니다."})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/telegram/webhook":
                expected = CFG.webhook_secret
                received = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
                if not expected or not hmac.compare_digest(received, expected):
                    json_response(self, 403, {"error": "forbidden"})
                    return
                update = read_json(self)
                handle_update(update)
                json_response(self, 200, {"ok": True})
                return

            if path == "/api/checkout":
                user = self.user()
                payload = read_json(self)
                product_id = payload.get("productId")
                if not isinstance(product_id, str) or len(product_id) > 80:
                    raise ValueError("상품을 선택해 주세요.")
                invoice_link = create_checkout(user["id"], product_id)
                json_response(self, 200, {"invoiceLink": invoice_link})
                return

            if path == "/api/game/action":
                user = self.user()
                json_response(self, 200, {"game": play_game_action(user["id"])})
                return

            if path == "/api/game/daily":
                user = self.user()
                json_response(self, 200, {"game": claim_daily_reward(user["id"])})
                return

            json_response(self, 404, {"error": "not found"})
        except PermissionError as error:
            json_response(self, 401, {"error": str(error)})
        except ValueError as error:
            json_response(self, 400, {"error": str(error)})
        except Exception as error:
            print(f"POST error: {error}")
            json_response(self, 500, {"error": "결제를 시작하지 못했습니다. 잠시 후 다시 시도해 주세요."})


def main() -> None:
    initialize_database()
    if CFG.run_mode == "polling":
        run_polling()
        return
    if CFG.run_mode != "web":
        raise RuntimeError("RUN_MODE는 polling 또는 web이어야 합니다.")
    if CFG.store_mode not in ("preview", "live"):
        raise RuntimeError("STORE_MODE는 preview 또는 live여야 합니다.")
    if not CFG.bot_token or CFG.bot_token == "PASTE_A_NEW_TOKEN_HERE":
        print("경고: .env에 새 BOT_TOKEN을 넣기 전에는 Telegram 결제가 동작하지 않습니다.")
    if not CFG.app_url or CFG.app_url.endswith("example.com"):
        print("경고: .env에 실제 APP_URL(HTTPS 주소)을 설정해야 Mini App 버튼이 열립니다.")
    print(f"Game Shop server listening on http://127.0.0.1:{CFG.port}")
    ThreadingHTTPServer(("0.0.0.0", CFG.port), ShopHandler).serve_forever()


if __name__ == "__main__":
    main()
