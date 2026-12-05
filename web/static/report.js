// Разбор для бизнеса: кнопка «Хочу обсудить» отмечает лида в CRM агентства.

const btn = document.getElementById("r-interest");
const thanks = document.getElementById("r-thanks");

if (btn) {
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      const res = await fetch(`/r/${encodeURIComponent(btn.dataset.token)}/interest`, { method: "POST" });
      if (!res.ok) throw new Error(String(res.status));
      btn.hidden = true;
      thanks.hidden = false;
    } catch {
      btn.disabled = false;
      btn.textContent = btn.dataset.retry || "Не получилось — попробуйте ещё раз";
    }
  });
}
