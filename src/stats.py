"""
Статистический слой A/B-теста поверх SQL.

Логика разделения ответственности:
  - analysis.sql  — считает агрегаты и готовит user-level датасет;
  - stats.py      — проверяет значимость, строит доверительные интервалы,
                    контролирует SRM и множественные сравнения.

Запуск:  python3 stats.py
"""

import sqlite3
import numpy as np
import pandas as pd
from scipy import stats

DB = "data/ab_test.db"
ALPHA = 0.05


# -----------------------------------------------------------------------------
# Вспомогательные функции
# -----------------------------------------------------------------------------
def two_proportion_ztest(x1, n1, x2, n2):
    """
    Двусторонний z-тест разности пропорций (pooled).
    Возвращает: lift (п.п.), z, p-value, 95% ДИ разности (unpooled, Wald).
    """
    p1, p2 = x1 / n1, x2 / n2
    # pooled — для теста
    p_pool = (x1 + x2) / (n1 + n2)
    se_pool = np.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
    z = (p2 - p1) / se_pool
    p_value = 2 * (1 - stats.norm.cdf(abs(z)))
    # unpooled — для доверительного интервала разности
    se_diff = np.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    ci_low = (p2 - p1) - stats.norm.ppf(1 - ALPHA / 2) * se_diff
    ci_high = (p2 - p1) + stats.norm.ppf(1 - ALPHA / 2) * se_diff
    return {
        "control_rate": p1,
        "treatment_rate": p2,
        "abs_lift_pp": (p2 - p1) * 100,
        "rel_lift_pct": (p2 / p1 - 1) * 100,
        "z": z,
        "p_value": p_value,
        "ci_low_pp": ci_low * 100,
        "ci_high_pp": ci_high * 100,
    }


def srm_check(counts):
    """Chi-square SRM-тест против ожидаемого сплита 50/50."""
    total = sum(counts)
    expected = [total / 2, total / 2]
    chi2, p = stats.chisquare(counts, expected)
    return chi2, p


def holm_bonferroni(pvals, labels, alpha=ALPHA):
    """Поправка Холма-Бонферрони (мощнее чистого Бонферрони, тот же контроль FWER)."""
    order = np.argsort(pvals)
    m = len(pvals)
    results = []
    reject_all_below = True
    for rank, idx in enumerate(order):
        adj_alpha = alpha / (m - rank)
        reject = (pvals[idx] < adj_alpha) and reject_all_below
        if not reject:
            reject_all_below = False
        results.append((labels[idx], pvals[idx], adj_alpha, reject))
    return results


# -----------------------------------------------------------------------------
# Загрузка user-level датасета (блок 7 из analysis.sql)
# -----------------------------------------------------------------------------
conn = sqlite3.connect(DB)
df = pd.read_sql(
    """
    WITH activation AS (
        SELECT DISTINCT user_id FROM funnel_events WHERE step='activated'
    )
    SELECT u.user_id, u.ab_group, u.platform, u.acquisition_channel,
           CASE WHEN a.user_id IS NOT NULL THEN 1 ELSE 0 END AS activated
    FROM users u
    LEFT JOIN activation a ON a.user_id = u.user_id
    """,
    conn,
)

print("=" * 70)
print("A/B-ТЕСТ: новый упрощённый онбординг — статистический разбор")
print("=" * 70)

# -----------------------------------------------------------------------------
# 0. SRM
# -----------------------------------------------------------------------------
grp = df["ab_group"].value_counts()
n_ctrl, n_treat = int(grp["control"]), int(grp["treatment"])
chi2, p_srm = srm_check([n_ctrl, n_treat])
print(f"\n[0] SRM-чек")
print(f"    control={n_ctrl}  treatment={n_treat}")
print(f"    chi2={chi2:.3f}  p={p_srm:.3f}  -> "
      f"{'OK, сплит валиден' if p_srm > 0.01 else 'ВНИМАНИЕ: SRM!'}")

# -----------------------------------------------------------------------------
# 1. Первичная метрика — activation rate
# -----------------------------------------------------------------------------
def agg(sub):
    return sub["activated"].sum(), len(sub)

xc, nc = agg(df[df.ab_group == "control"])
xt, nt = agg(df[df.ab_group == "treatment"])
r = two_proportion_ztest(xc, nc, xt, nt)

print(f"\n[1] ПЕРВИЧНАЯ МЕТРИКА: activation rate (первая транзакция за 7д)")
print(f"    control   : {r['control_rate']*100:.2f}%  ({xc}/{nc})")
print(f"    treatment : {r['treatment_rate']*100:.2f}%  ({xt}/{nt})")
print(f"    абс. lift : {r['abs_lift_pp']:+.2f} п.п.   "
      f"(95% ДИ [{r['ci_low_pp']:+.2f}; {r['ci_high_pp']:+.2f}])")
print(f"    отн. lift : {r['rel_lift_pct']:+.1f}%")
print(f"    z={r['z']:.2f}  p={r['p_value']:.2e}  -> "
      f"{'ЗНАЧИМО' if r['p_value'] < ALPHA else 'не значимо'}")

# -----------------------------------------------------------------------------
# 2. Сегментный разрез по платформе + поправка на множественные сравнения
# -----------------------------------------------------------------------------
print(f"\n[2] СЕГМЕНТЫ по платформе (с поправкой Холма-Бонферрони)")
seg_results = {}
pvals, labels = [], []
for plat in ["mobile", "desktop"]:
    sub = df[df.platform == plat]
    xc, nc = agg(sub[sub.ab_group == "control"])
    xt, nt = agg(sub[sub.ab_group == "treatment"])
    rr = two_proportion_ztest(xc, nc, xt, nt)
    seg_results[plat] = rr
    pvals.append(rr["p_value"])
    labels.append(plat)
    print(f"    {plat:8s}: {rr['control_rate']*100:.2f}% -> "
          f"{rr['treatment_rate']*100:.2f}%  "
          f"lift {rr['abs_lift_pp']:+.2f} п.п. "
          f"(95% ДИ [{rr['ci_low_pp']:+.2f}; {rr['ci_high_pp']:+.2f}])  "
          f"p={rr['p_value']:.2e}")

print(f"\n    Поправка на {len(pvals)} сравнения (FWER, Холм):")
for lbl, p, adj_a, rej in holm_bonferroni(np.array(pvals), labels):
    print(f"      {lbl:8s}: p={p:.2e}  порог={adj_a:.4f}  -> "
          f"{'значимо' if rej else 'НЕ значимо'}")

# -----------------------------------------------------------------------------
# 3. Guardrail: средний и медианный чек первой транзакции
# -----------------------------------------------------------------------------
amt = pd.read_sql(
    """
    WITH ranked AS (
        SELECT user_id, amount,
               ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY txn_ts) rn
        FROM transactions WHERE status='success'
    )
    SELECT u.ab_group, r.amount
    FROM ranked r JOIN users u ON u.user_id=r.user_id
    WHERE r.rn=1
    """,
    conn,
)
ac = amt[amt.ab_group == "control"]["amount"]
at = amt[amt.ab_group == "treatment"]["amount"]
t_stat, p_amt = stats.ttest_ind(ac, at, equal_var=False)
print(f"\n[3] GUARDRAIL: чек первой транзакции")
print(f"    control  : avg={ac.mean():.0f}  median={ac.median():.0f}")
print(f"    treatment: avg={at.mean():.0f}  median={at.median():.0f}")
print(f"    t-test (Welch) p={p_amt:.3f} -> "
      f"{'РАЗЛИЧИЕ (насторожиться)' if p_amt < ALPHA else 'различий нет — чек не деградировал'}")

# -----------------------------------------------------------------------------
# 4. Guardrail: доля тикетов по регистрации
# -----------------------------------------------------------------------------
tick = pd.read_sql(
    """
    WITH t AS (
        SELECT user_id,
               MAX(CASE WHEN category='registration' THEN 1 ELSE 0 END) reg
        FROM support_tickets GROUP BY user_id
    )
    SELECT u.ab_group,
           SUM(COALESCE(t.reg,0)) reg_tickets,
           COUNT(*) users
    FROM users u LEFT JOIN t ON t.user_id=u.user_id
    GROUP BY u.ab_group
    """,
    conn,
)
row_c = tick[tick.ab_group == "control"].iloc[0]
row_t = tick[tick.ab_group == "treatment"].iloc[0]
rt = two_proportion_ztest(int(row_c.reg_tickets), int(row_c.users),
                          int(row_t.reg_tickets), int(row_t.users))
print(f"\n[4] GUARDRAIL: тикеты по теме 'регистрация'")
print(f"    control  : {rt['control_rate']*100:.2f}%")
print(f"    treatment: {rt['treatment_rate']*100:.2f}%  "
      f"(lift {rt['abs_lift_pp']:+.2f} п.п., p={rt['p_value']:.2e})")
print(f"    -> {'снижение нагрузки на саппорт (бонус)' if rt['abs_lift_pp'] < 0 and rt['p_value']<ALPHA else 'без роста'}")

# -----------------------------------------------------------------------------
# 5. Оценка эффекта в абсолюте (продуктовый вывод)
# -----------------------------------------------------------------------------
overall = two_proportion_ztest(*agg(df[df.ab_group=="control"]),
                               *agg(df[df.ab_group=="treatment"]))
mob = seg_results["mobile"]
# гипотетический месячный приток по платформам (для иллюстрации sizing)
monthly_new_mobile = 50_000
extra_mobile = monthly_new_mobile * mob["abs_lift_pp"] / 100
print(f"\n[5] IMPACT SIZING (иллюстрация)")
print(f"    При ~{monthly_new_mobile:,} новых mobile-регистраций/мес и lift "
      f"{mob['abs_lift_pp']:+.1f} п.п.")
print(f"    => доп. активированных пользователей: ~{extra_mobile:,.0f}/мес")

conn.close()
print("\n" + "=" * 70)
