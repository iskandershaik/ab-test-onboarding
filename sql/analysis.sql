-- =============================================================================
-- A/B-ТЕСТ: новый упрощённый онбординг финтех-приложения
-- Аналитическая часть на SQL (диалект SQLite; переносится на PostgreSQL с
-- минимальными правками — см. комментарии).
--
-- Первичная метрика : activation rate = доля пользователей, совершивших первую
--                     успешную транзакцию в течение 7 дней после регистрации.
-- Гипотеза          : упрощённая форма снижает трение -> растёт активация.
--
-- Файл разбит на блоки. Каждый блок самодостаточен и запускается отдельно.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 0. SRM-ЧЕК (Sample Ratio Mismatch)
--    Прежде чем читать метрики — убеждаемся, что рандомизация не сломана.
--    Ожидаем 50/50. Хи-квадрат считаем в stats.py, здесь — наблюдаемые доли.
-- -----------------------------------------------------------------------------
SELECT
    ab_group,
    COUNT(*)                                              AS users,
    ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2)    AS share_pct
FROM users
GROUP BY ab_group;


-- -----------------------------------------------------------------------------
-- 1. ПЕРВИЧНАЯ МЕТРИКА: activation rate по группам
--    "Активирован" = есть событие 'activated' в воронке (первая транзакция в 7д).
-- -----------------------------------------------------------------------------
WITH activation AS (
    SELECT DISTINCT user_id
    FROM funnel_events
    WHERE step = 'activated'
)
SELECT
    u.ab_group,
    COUNT(*)                                        AS users,
    COUNT(a.user_id)                                AS activated,
    ROUND(100.0 * COUNT(a.user_id) / COUNT(*), 2)   AS activation_rate_pct
FROM users u
LEFT JOIN activation a ON a.user_id = u.user_id
GROUP BY u.ab_group;


-- -----------------------------------------------------------------------------
-- 2. ВОРОНКА ПО ШАГАМ (step-by-step conversion) по группам
--    Показывает, ГДЕ именно новый онбординг даёт эффект.
--    Каждый шаг — доля от всех пользователей группы (overall conversion).
-- -----------------------------------------------------------------------------
WITH steps AS (
    SELECT user_id, step
    FROM funnel_events
    GROUP BY user_id, step          -- дедуп на случай повторных событий
),
by_group AS (
    SELECT
        u.ab_group,
        COUNT(DISTINCT u.user_id)                                          AS total,
        COUNT(DISTINCT CASE WHEN s.step='opened_app'     THEN u.user_id END) AS opened,
        COUNT(DISTINCT CASE WHEN s.step='started_form'   THEN u.user_id END) AS started,
        COUNT(DISTINCT CASE WHEN s.step='submitted_form' THEN u.user_id END) AS submitted,
        COUNT(DISTINCT CASE WHEN s.step='verified'       THEN u.user_id END) AS verified,
        COUNT(DISTINCT CASE WHEN s.step='activated'      THEN u.user_id END) AS activated
    FROM users u
    LEFT JOIN steps s ON s.user_id = u.user_id
    GROUP BY u.ab_group
)
SELECT
    ab_group,
    total,
    ROUND(100.0*opened    /total, 1) AS opened_pct,
    ROUND(100.0*started   /total, 1) AS started_pct,
    ROUND(100.0*submitted /total, 1) AS submitted_pct,   -- <- сюда бьёт эффект
    ROUND(100.0*verified  /total, 1) AS verified_pct,
    ROUND(100.0*activated /total, 1) AS activated_pct
FROM by_group;


-- -----------------------------------------------------------------------------
-- 2b. STEP-TO-STEP conversion (доля перехода между соседними шагами)
--     Изолирует эффект конкретного шага (form completion), убирая эффект
--     "накопления" по воронке.
-- -----------------------------------------------------------------------------
WITH steps AS (
    SELECT DISTINCT user_id, step FROM funnel_events
),
g AS (
    SELECT
        u.ab_group,
        COUNT(DISTINCT CASE WHEN s.step='started_form'   THEN u.user_id END) AS started,
        COUNT(DISTINCT CASE WHEN s.step='submitted_form' THEN u.user_id END) AS submitted
    FROM users u LEFT JOIN steps s ON s.user_id=u.user_id
    GROUP BY u.ab_group
)
SELECT
    ab_group,
    started,
    submitted,
    ROUND(100.0*submitted/started, 2) AS start_to_submit_pct  -- ключевой шаг формы
FROM g;


-- -----------------------------------------------------------------------------
-- 3. РАЗРЕЗ ПО СЕГМЕНТАМ (platform) — где живёт эффект
--    Именно этот разрез превращает "средний lift" в продуктовое решение.
-- -----------------------------------------------------------------------------
WITH activation AS (
    SELECT DISTINCT user_id FROM funnel_events WHERE step='activated'
)
SELECT
    u.platform,
    u.ab_group,
    COUNT(*)                                       AS users,
    COUNT(a.user_id)                               AS activated,
    ROUND(100.0*COUNT(a.user_id)/COUNT(*), 2)      AS activation_rate_pct
FROM users u
LEFT JOIN activation a ON a.user_id=u.user_id
GROUP BY u.platform, u.ab_group
ORDER BY u.platform, u.ab_group;


-- -----------------------------------------------------------------------------
-- 3b. Разрез по каналу привлечения (для проверки гипотезы про paid-трафик)
-- -----------------------------------------------------------------------------
WITH activation AS (
    SELECT DISTINCT user_id FROM funnel_events WHERE step='activated'
)
SELECT
    u.acquisition_channel,
    u.ab_group,
    COUNT(*)                                       AS users,
    ROUND(100.0*COUNT(a.user_id)/COUNT(*), 2)      AS activation_rate_pct
FROM users u
LEFT JOIN activation a ON a.user_id=u.user_id
GROUP BY u.acquisition_channel, u.ab_group
ORDER BY u.acquisition_channel, u.ab_group;


-- -----------------------------------------------------------------------------
-- 4. GUARDRAIL #1: средний чек первой транзакции
--    Проверяем, что рост активации не идёт за счёт "мусорных" мелких платежей.
--    Берём ПЕРВУЮ успешную транзакцию каждого пользователя (оконная функция).
-- -----------------------------------------------------------------------------
WITH ranked AS (
    SELECT
        t.user_id,
        t.amount,
        ROW_NUMBER() OVER (PARTITION BY t.user_id ORDER BY t.txn_ts) AS rn
    FROM transactions t
    WHERE t.status = 'success'
),
first_txn AS (
    SELECT user_id, amount FROM ranked WHERE rn = 1
)
SELECT
    u.ab_group,
    COUNT(*)                          AS activated_users,
    ROUND(AVG(f.amount), 1)           AS avg_first_amount,
    ROUND(MIN(f.amount), 1)           AS min_amount,
    ROUND(MAX(f.amount), 1)           AS max_amount
FROM first_txn f
JOIN users u ON u.user_id = f.user_id
GROUP BY u.ab_group;
-- Медиана: в PostgreSQL -> PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY amount).
-- В SQLite нативной перцентильной функции нет, поэтому медиану считаем в stats.py.


-- -----------------------------------------------------------------------------
-- 5. GUARDRAIL #2: нагрузка на поддержку
--    Новый онбординг не должен генерить вопросы. Смотрим долю пользователей
--    с тикетом (всего и по категории 'registration').
-- -----------------------------------------------------------------------------
WITH tickets AS (
    SELECT
        user_id,
        MAX(CASE WHEN category='registration' THEN 1 ELSE 0 END) AS has_reg_ticket,
        1 AS has_any_ticket
    FROM support_tickets
    GROUP BY user_id
)
SELECT
    u.ab_group,
    COUNT(*)                                                      AS users,
    ROUND(100.0*COUNT(t.user_id)/COUNT(*), 2)                     AS any_ticket_pct,
    ROUND(100.0*SUM(COALESCE(t.has_reg_ticket,0))/COUNT(*), 2)    AS reg_ticket_pct
FROM users u
LEFT JOIN tickets t ON t.user_id=u.user_id
GROUP BY u.ab_group;


-- -----------------------------------------------------------------------------
-- 6. GUARDRAIL #3 / доп. метрика: time-to-activation (скорость активации)
--    Считаем часы между регистрацией и первой транзакцией.
--    (julianday — способ SQLite; в PostgreSQL: EXTRACT(EPOCH FROM ...)/3600.)
-- -----------------------------------------------------------------------------
WITH first_txn AS (
    SELECT user_id, MIN(txn_ts) AS first_ts
    FROM transactions WHERE status='success'
    GROUP BY user_id
)
SELECT
    u.ab_group,
    COUNT(*) AS activated_users,
    ROUND(AVG( (julianday(f.first_ts) - julianday(u.registration_ts)) * 24 ), 1)
        AS avg_hours_to_activation
FROM users u
JOIN first_txn f ON f.user_id=u.user_id
GROUP BY u.ab_group;


-- -----------------------------------------------------------------------------
-- 7. СВОДКА для экспорта в статтесты (одна строка на пользователя)
--    Именно этот датасет читает stats.py: флаги активации + сегменты.
-- -----------------------------------------------------------------------------
WITH activation AS (
    SELECT DISTINCT user_id FROM funnel_events WHERE step='activated'
)
SELECT
    u.user_id,
    u.ab_group,
    u.platform,
    u.acquisition_channel,
    CASE WHEN a.user_id IS NOT NULL THEN 1 ELSE 0 END AS activated
FROM users u
LEFT JOIN activation a ON a.user_id=u.user_id;
