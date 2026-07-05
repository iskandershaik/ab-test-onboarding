select
    ab_group,
    count(*) as users,
    round(100.0 * count(*) / sum(count(*)) over (), 2) as share_pct
from users
group by ab_group;


with activation as (
    select distinct user_id
    from funnel_events
    where step = 'activated'
)
select
    u.ab_group,
    count(*) as users,
    count(a.user_id) as activated,
    round(100.0 * count(a.user_id) / count(*), 2) as activation_rate_pct
from users u
left join activation a on a.user_id = u.user_id
group by u.ab_group;


with steps as (
    select user_id, step
    from funnel_events
    group by user_id, step
),
by_group as (
    select
        u.ab_group,
        count(distinct u.user_id) as total,
        count(distinct case when s.step = 'opened_app' then u.user_id end) as opened,
        count(distinct case when s.step = 'started_form' then u.user_id end) as started,
        count(distinct case when s.step = 'submitted_form' then u.user_id end) as submitted,
        count(distinct case when s.step = 'verified' then u.user_id end) as verified,
        count(distinct case when s.step = 'activated' then u.user_id end) as activated
    from users u
    left join steps s on s.user_id = u.user_id
    group by u.ab_group
)
select
    ab_group,
    total,
    round(100.0 * opened / total, 1) as opened_pct,
    round(100.0 * started / total, 1) as started_pct,
    round(100.0 * submitted / total, 1) as submitted_pct,
    round(100.0 * verified / total, 1) as verified_pct,
    round(100.0 * activated / total, 1) as activated_pct
from by_group;


with steps as (
    select distinct user_id, step from funnel_events
),
g as (
    select
        u.ab_group,
        count(distinct case when s.step = 'started_form' then u.user_id end) as started,
        count(distinct case when s.step = 'submitted_form' then u.user_id end) as submitted
    from users u
    left join steps s on s.user_id = u.user_id
    group by u.ab_group
)
select
    ab_group,
    started,
    submitted,
    round(100.0 * submitted / started, 2) as start_to_submit_pct
from g;


with activation as (
    select distinct user_id from funnel_events where step = 'activated'
)
select
    u.platform,
    u.ab_group,
    count(*) as users,
    count(a.user_id) as activated,
    round(100.0 * count(a.user_id) / count(*), 2) as activation_rate_pct
from users u
left join activation a on a.user_id = u.user_id
group by u.platform, u.ab_group
order by u.platform, u.ab_group;


with activation as (
    select distinct user_id from funnel_events where step = 'activated'
)
select
    u.acquisition_channel,
    u.ab_group,
    count(*) as users,
    round(100.0 * count(a.user_id) / count(*), 2) as activation_rate_pct
from users u
left join activation a on a.user_id = u.user_id
group by u.acquisition_channel, u.ab_group
order by u.acquisition_channel, u.ab_group;


with ranked as (
    select
        t.user_id,
        t.amount,
        row_number() over (partition by t.user_id order by t.txn_ts) as rn
    from transactions t
    where t.status = 'success'
),
first_txn as (
    select user_id, amount from ranked where rn = 1
)
select
    u.ab_group,
    count(*) as activated_users,
    round(avg(f.amount), 1) as avg_first_amount,
    round(min(f.amount), 1) as min_amount,
    round(max(f.amount), 1) as max_amount
from first_txn f
join users u on u.user_id = f.user_id
group by u.ab_group;


with tickets as (
    select
        user_id,
        max(case when category = 'registration' then 1 else 0 end) as has_reg_ticket
    from support_tickets
    group by user_id
)
select
    u.ab_group,
    count(*) as users,
    round(100.0 * count(t.user_id) / count(*), 2) as any_ticket_pct,
    round(100.0 * sum(coalesce(t.has_reg_ticket, 0)) / count(*), 2) as reg_ticket_pct
from users u
left join tickets t on t.user_id = u.user_id
group by u.ab_group;


with first_txn as (
    select user_id, min(txn_ts) as first_ts
    from transactions where status = 'success'
    group by user_id
)
select
    u.ab_group,
    count(*) as activated_users,
    round(avg((julianday(f.first_ts) - julianday(u.registration_ts)) * 24), 1) as avg_hours_to_activation
from users u
join first_txn f on f.user_id = u.user_id
group by u.ab_group;
