import numpy as np
import pandas as pd
import sqlite3
from datetime import datetime, timedelta

SEED = 42
rng = np.random.default_rng(SEED)

N = 40_000
EXP_START = datetime(2025, 4, 1)
EXP_DAYS = 21

user_id = np.arange(1, N + 1)
ab_group = rng.choice(["control", "treatment"], size=N, p=[0.5, 0.5])
platform = rng.choice(["mobile", "desktop"], size=N, p=[0.66, 0.34])
channel = rng.choice(
    ["organic", "paid_social", "referral", "paid_search"],
    size=N, p=[0.40, 0.30, 0.15, 0.15],
)
region = rng.choice(
    ["center", "north_west", "south", "ural", "siberia"],
    size=N, p=[0.34, 0.18, 0.20, 0.16, 0.12],
)

reg_offset_days = rng.integers(0, EXP_DAYS, size=N)
reg_offset_sec = rng.integers(0, 86400, size=N)
registration_ts = [
    EXP_START + timedelta(days=int(d), seconds=int(s))
    for d, s in zip(reg_offset_days, reg_offset_sec)
]

users = pd.DataFrame({
    "user_id": user_id,
    "registration_ts": registration_ts,
    "ab_group": ab_group,
    "platform": platform,
    "acquisition_channel": channel,
    "region": region,
})

is_treat = (users["ab_group"] == "treatment").to_numpy()
is_mobile = (users["platform"] == "mobile").to_numpy()
is_paid = users["acquisition_channel"].isin(["paid_social", "paid_search"]).to_numpy()

p_open = np.full(N, 0.985)
p_start = np.full(N, 0.86)
p_submit = np.full(N, 0.72)
p_verify = np.full(N, 0.89)
p_activate = np.full(N, 0.58)

submit_lift = np.zeros(N)
submit_lift[is_treat & is_mobile] = 0.075
submit_lift[is_treat & ~is_mobile] = 0.010
submit_lift[is_treat & is_paid] += 0.015
p_submit = np.clip(p_submit + submit_lift, 0, 0.99)

act_lift = np.zeros(N)
act_lift[is_treat & is_mobile] = 0.020
act_lift[is_treat & ~is_mobile] = -0.005
p_activate = np.clip(p_activate + act_lift, 0, 0.99)

def bernoulli(p):
    return rng.random(N) < p

opened = bernoulli(p_open)
started = opened & bernoulli(p_start)
submitted = started & bernoulli(p_submit)
verified = submitted & bernoulli(p_verify)
activated = verified & bernoulli(p_activate)

reg_ts = users["registration_ts"].to_numpy()

def step_ts(base_ts_arr, mask, min_min, max_min):
    out = {}
    idx = np.where(mask)[0]
    delays = rng.integers(min_min, max_min, size=len(idx))
    for j, i in zip(idx, delays):
        out[j] = pd.Timestamp(base_ts_arr[j]) + timedelta(minutes=int(i))
    return out

steps = [
    ("opened_app", opened, 0, 2),
    ("started_form", started, 1, 5),
    ("submitted_form", submitted, 2, 15),
    ("verified", verified, 10, 2880),
    ("activated", activated, 60, 10080),
]

funnel_rows = []
for step_name, mask, lo, hi in steps:
    ts_map = step_ts(reg_ts, mask, lo, hi)
    for i, ts in ts_map.items():
        funnel_rows.append((int(user_id[i]), step_name, ts))

funnel = pd.DataFrame(funnel_rows, columns=["user_id", "step", "event_ts"])

act_idx = np.where(activated)[0]
n_act = len(act_idx)
first_amount = np.round(rng.lognormal(mean=8.2, sigma=0.6, size=n_act), 2)

txn_rows = []
for k, i in enumerate(act_idx):
    base = pd.Timestamp(reg_ts[i]) + timedelta(minutes=int(rng.integers(60, 10080)))
    txn_rows.append((int(user_id[i]), base, float(first_amount[k]), "success"))
    n_extra = rng.poisson(0.8)
    for _ in range(n_extra):
        t = base + timedelta(minutes=int(rng.integers(30, 10080)))
        amt = round(float(rng.lognormal(8.2, 0.6)), 2)
        status = "success" if rng.random() < 0.94 else "failed"
        txn_rows.append((int(user_id[i]), t, amt, status))

transactions = pd.DataFrame(txn_rows, columns=["user_id", "txn_ts", "amount", "status"])

ticket_rows = []
for i in range(N):
    reg_ticket_p = 0.035 if is_treat[i] else 0.05
    if rng.random() < reg_ticket_p:
        t = pd.Timestamp(reg_ts[i]) + timedelta(minutes=int(rng.integers(5, 4000)))
        ticket_rows.append((int(user_id[i]), t, "registration"))
    n_other = rng.poisson(0.12)
    for _ in range(n_other):
        cat = rng.choice(["payments", "account", "other"], p=[0.5, 0.3, 0.2])
        t = pd.Timestamp(reg_ts[i]) + timedelta(minutes=int(rng.integers(60, 20160)))
        ticket_rows.append((int(user_id[i]), t, str(cat)))

support = pd.DataFrame(ticket_rows, columns=["user_id", "created_ts", "category"])

def to_iso(df, cols):
    df = df.copy()
    for c in cols:
        df[c] = pd.to_datetime(df[c]).dt.strftime("%Y-%m-%d %H:%M:%S")
    return df

conn = sqlite3.connect("data/ab_test.db")
to_iso(users, ["registration_ts"]).to_sql("users", conn, if_exists="replace", index=False)
to_iso(funnel, ["event_ts"]).to_sql("funnel_events", conn, if_exists="replace", index=False)
to_iso(transactions, ["txn_ts"]).to_sql("transactions", conn, if_exists="replace", index=False)
to_iso(support, ["created_ts"]).to_sql("support_tickets", conn, if_exists="replace", index=False)

cur = conn.cursor()
cur.execute("create index idx_funnel_user on funnel_events(user_id)")
cur.execute("create index idx_txn_user on transactions(user_id)")
cur.execute("create index idx_ticket_user on support_tickets(user_id)")
cur.execute("create index idx_users_group on users(ab_group)")
conn.commit()

act_users = set(funnel.loc[funnel["step"] == "activated", "user_id"])
users["activated"] = users["user_id"].isin(act_users)
print("users:", len(users))
print(users.groupby("ab_group")["activated"].mean().round(4))
print(users.groupby(["platform", "ab_group"])["activated"].mean().round(4))
conn.close()
