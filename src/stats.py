import sqlite3
import numpy as np
import pandas as pd
from scipy import stats

DB = "data/ab_test.db"
ALPHA = 0.05

def two_proportion_ztest(x1, n1, x2, n2):
    p1, p2 = x1 / n1, x2 / n2
    p_pool = (x1 + x2) / (n1 + n2)
    se_pool = np.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
    z = (p2 - p1) / se_pool
    p_value = 2 * (1 - stats.norm.cdf(abs(z)))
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
    total = sum(counts)
    expected = [total / 2, total / 2]
    chi2, p = stats.chisquare(counts, expected)
    return chi2, p

def holm_bonferroni(pvals, labels, alpha=ALPHA):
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

conn = sqlite3.connect(DB)
df = pd.read_sql(
    """
    with activation as (
        select distinct user_id from funnel_events where step = 'activated'
    )
    select u.user_id, u.ab_group, u.platform, u.acquisition_channel,
           case when a.user_id is not null then 1 else 0 end as activated
    from users u
    left join activation a on a.user_id = u.user_id
    """,
    conn,
)

def agg(sub):
    return sub["activated"].sum(), len(sub)

grp = df["ab_group"].value_counts()
n_ctrl, n_treat = int(grp["control"]), int(grp["treatment"])
chi2, p_srm = srm_check([n_ctrl, n_treat])
print("[0] SRM")
print(f"    control={n_ctrl}  treatment={n_treat}")
print(f"    chi2={chi2:.3f}  p={p_srm:.3f}  -> "
      f"{'ok' if p_srm > 0.01 else 'SRM!'}")

xc, nc = agg(df[df.ab_group == "control"])
xt, nt = agg(df[df.ab_group == "treatment"])
r = two_proportion_ztest(xc, nc, xt, nt)
print("\n[1] activation rate")
print(f"    control   : {r['control_rate']*100:.2f}%  ({xc}/{nc})")
print(f"    treatment : {r['treatment_rate']*100:.2f}%  ({xt}/{nt})")
print(f"    lift      : {r['abs_lift_pp']:+.2f} pp   "
      f"(95% ci [{r['ci_low_pp']:+.2f}; {r['ci_high_pp']:+.2f}])")
print(f"    z={r['z']:.2f}  p={r['p_value']:.2e}  -> "
      f"{'significant' if r['p_value'] < ALPHA else 'not significant'}")

print("\n[2] segments (platform, holm-bonferroni)")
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
          f"lift {rr['abs_lift_pp']:+.2f} pp "
          f"(95% ci [{rr['ci_low_pp']:+.2f}; {rr['ci_high_pp']:+.2f}])  "
          f"p={rr['p_value']:.2e}")

print(f"\n    correction over {len(pvals)} tests:")
for lbl, p, adj_a, rej in holm_bonferroni(np.array(pvals), labels):
    print(f"      {lbl:8s}: p={p:.2e}  threshold={adj_a:.4f}  -> "
          f"{'significant' if rej else 'not significant'}")

amt = pd.read_sql(
    """
    with ranked as (
        select user_id, amount,
               row_number() over (partition by user_id order by txn_ts) rn
        from transactions where status = 'success'
    )
    select u.ab_group, r.amount
    from ranked r join users u on u.user_id = r.user_id
    where r.rn = 1
    """,
    conn,
)
ac = amt[amt.ab_group == "control"]["amount"]
at = amt[amt.ab_group == "treatment"]["amount"]
t_stat, p_amt = stats.ttest_ind(ac, at, equal_var=False)
print("\n[3] guardrail: first transaction amount")
print(f"    control  : avg={ac.mean():.0f}  median={ac.median():.0f}")
print(f"    treatment: avg={at.mean():.0f}  median={at.median():.0f}")
print(f"    welch p={p_amt:.3f} -> "
      f"{'difference' if p_amt < ALPHA else 'no difference'}")

tick = pd.read_sql(
    """
    with t as (
        select user_id,
               max(case when category = 'registration' then 1 else 0 end) reg
        from support_tickets group by user_id
    )
    select u.ab_group,
           sum(coalesce(t.reg, 0)) reg_tickets,
           count(*) users
    from users u left join t on t.user_id = u.user_id
    group by u.ab_group
    """,
    conn,
)
row_c = tick[tick.ab_group == "control"].iloc[0]
row_t = tick[tick.ab_group == "treatment"].iloc[0]
rt = two_proportion_ztest(int(row_c.reg_tickets), int(row_c.users),
                          int(row_t.reg_tickets), int(row_t.users))
print("\n[4] guardrail: registration support tickets")
print(f"    control  : {rt['control_rate']*100:.2f}%")
print(f"    treatment: {rt['treatment_rate']*100:.2f}%  "
      f"(lift {rt['abs_lift_pp']:+.2f} pp, p={rt['p_value']:.2e})")

mob = seg_results["mobile"]
monthly_new_mobile = 50_000
extra_mobile = monthly_new_mobile * mob["abs_lift_pp"] / 100
print("\n[5] impact")
print(f"    {monthly_new_mobile:,} new mobile users/month at lift "
      f"{mob['abs_lift_pp']:+.1f} pp")
print(f"    -> ~{extra_mobile:,.0f} extra activated/month")

conn.close()
