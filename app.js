const telegram = window.Telegram?.WebApp;
const initData = telegram?.initData || "";
const $ = (selector) => document.querySelector(selector);

if (telegram) {
  telegram.ready();
  telegram.expand();
  telegram.setHeaderColor?.("#070a11");
  telegram.setBackgroundColor?.("#070a11");
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.add("show");
  window.clearTimeout(toast.timer);
  toast.timer = window.setTimeout(() => node.classList.remove("show"), 3500);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Telegram-Init-Data": initData,
      ...(options.headers || {}),
    },
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "요청을 처리하지 못했습니다.");
  return data;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>'"]/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  }[char]));
}

async function loadProfile() {
  try {
    const { user } = await api("/api/profile");
    $("#welcome-name").textContent = `${user.first_name}님, 환영합니다`;
  } catch (_) {
    if (!telegram) $("#welcome-name").textContent = "Telegram에서 상점을 열어 주세요";
  }
}

async function loadProducts() {
  const container = $("#product-list");
  try {
    const { products } = await api("/api/products");
    if (!products.length) {
      container.innerHTML = '<div class="empty">현재 판매 중인 상품이 없습니다.</div>';
      return;
    }
    container.innerHTML = products.map((product) => `
      <article class="product">
        <div class="product-meta">⭐ ${product.price_stars.toLocaleString()} Stars${product.stock !== null ? ` · 재고 ${product.stock}` : ""}</div>
        <h3>${escapeHtml(product.title)}</h3>
        <p>${escapeHtml(product.description)}</p>
        <button class="buy-button" data-product-id="${escapeHtml(product.id)}">Stars로 구매하기</button>
      </article>
    `).join("");
    document.querySelectorAll(".buy-button").forEach((button) => {
      button.addEventListener("click", () => buy(button));
    });
  } catch (error) {
    container.innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`;
  }
}

function renderGame(game) {
  $("#coin-balance").textContent = game.coins.toLocaleString();
  $("#energy-balance").textContent = game.energy;
  $("#energy-max").textContent = game.max_energy;
  $("#energy-progress").style.width = `${(game.energy / game.max_energy) * 100}%`;
  $("#level-balance").textContent = game.level;
  $("#xp-label").textContent = `${game.xp} / ${game.next_level_xp} XP`;
  $("#xp-progress").style.width = `${Math.min(100, (game.xp / game.next_level_xp) * 100)}%`;
  $("#daily-button").disabled = game.daily_claimed;
  $("#daily-button").textContent = game.daily_claimed
    ? "✅ 오늘의 보상을 받았습니다"
    : "🎁 오늘의 보상 받기 · +100 코인";
}

async function loadGame() {
  try {
    const { game } = await api("/api/game");
    renderGame(game);
  } catch (error) {
    $("#game-status").textContent = error.message;
  }
}

async function performGameAction(path, successMessage) {
  const buttons = [$("#play-button"), $("#daily-button")];
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const { game } = await api(path, { method: "POST", body: "{}" });
    renderGame(game);
    const detail = game.encounter ? `${game.encounter} ` : "";
    const levelUp = game.level_up ? ` 레벨 ${game.level} 달성!` : "";
    toast(`${detail}${successMessage} +${game.earned_coins.toLocaleString()} 코인${levelUp}`);
  } catch (error) {
    toast(error.message);
    await loadGame();
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
    await loadGame();
  }
}

async function buy(button) {
  if (!telegram) {
    toast("Telegram 앱에서 열어야 결제할 수 있습니다.");
    return;
  }
  button.disabled = true;
  const original = button.textContent;
  button.textContent = "결제창을 여는 중…";
  try {
    const { invoiceLink } = await api("/api/checkout", {
      method: "POST",
      body: JSON.stringify({ productId: button.dataset.productId }),
    });
    telegram.openInvoice(invoiceLink, (status) => {
      if (status === "paid") {
        toast("결제가 완료되었습니다. 텔레그램 채팅에서 지급 안내를 확인하세요.");
        loadOrders();
      } else if (status !== "cancelled") {
        toast("결제가 완료되지 않았습니다.");
      }
    });
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}

async function loadOrders() {
  const container = $("#order-list");
  container.innerHTML = '<div class="loading">구매 내역을 불러오는 중…</div>';
  try {
    const { orders } = await api("/api/orders");
    container.innerHTML = orders.length ? orders.map((order) => `
      <article class="order">
        <div class="order-top"><strong>${escapeHtml(order.product_title)}</strong><span class="paid">결제 완료</span></div>
        <p>주문 #${escapeHtml(order.id)} · ⭐ ${order.price_stars.toLocaleString()}</p>
        <p>${escapeHtml(order.delivery_message)}</p>
      </article>
    `).join("") : '<div class="empty">구매 내역이 없습니다.</div>';
  } catch (error) {
    container.innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`;
  }
}

document.querySelectorAll(".nav-item").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".nav-item").forEach((item) => item.classList.remove("active"));
    document.querySelectorAll("main > section[id$='-view']").forEach((view) => view.classList.add("hidden"));
    button.classList.add("active");
    $("#" + button.dataset.view).classList.remove("hidden");
    if (button.dataset.view === "orders-view") loadOrders();
  });
});

$("#play-button").addEventListener("click", () => performGameAction("/api/game/action", "탐험 완료!"));
$("#daily-button").addEventListener("click", () => performGameAction("/api/game/daily", "출석 보상 획득!"));

loadProfile();
loadGame();
loadProducts();
