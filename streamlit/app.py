"""Stationeers on Steam: findings from the Airflow + dbt + Snowflake pipeline.

Reads the dbt marts (and a few staging views) in Snowflake with a key-pair user: the pipeline's
user in Docker, a read-only dashboard user on Streamlit Community Cloud.
Every number and insight sentence is computed from the data at page load.
Run locally: `docker compose up -d streamlit` -> http://localhost:8501.
Also deployable to Streamlit Community Cloud (see README).
"""

from __future__ import annotations

import os
from decimal import Decimal

import altair as alt
import numpy as np
import pandas as pd
import snowflake.connector
from cryptography.hazmat.primitives import serialization
import streamlit as st

# Dark-mode steps of the reference palette, validated as a pair against SURFACE
# (all checks pass, both clear 3:1 contrast).
SURFACE = "#191919"  # page and chart background; also the gap/ring colour between marks
BLUE = "#338ced"
ORANGE = "#e76624"
INK = "#efefef"      # primary text
INK_2 = "#9c9c9c"    # secondary text, reference lines

st.set_page_config(page_title="Stationeers on Steam", page_icon="🚀", layout="wide")


# ------------------------------------------------------------------ data access
def setting(name: str, default: str | None = None) -> str | None:
    """A config value from the environment (Docker / .env) or Streamlit secrets (Streamlit Cloud)."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        return st.secrets.get(name, default)
    except Exception:  # no secrets file at all, e.g. when running in Docker
        return default


def private_key_der() -> bytes:
    """The Snowflake key as DER bytes: from SNOWFLAKE_PRIVATE_KEY (the PEM text itself, used on
    Streamlit Cloud) or else from the file at SNOWFLAKE_PRIVATE_KEY_PATH (used in Docker)."""
    pem, path = setting("SNOWFLAKE_PRIVATE_KEY"), setting("SNOWFLAKE_PRIVATE_KEY_PATH")
    if pem:
        pem_bytes = pem.strip().encode()
    elif path:
        with open(path, "rb") as f:
            pem_bytes = f.read()
    else:
        raise RuntimeError("no Snowflake key configured: set SNOWFLAKE_PRIVATE_KEY (Streamlit secrets) "
                           "or SNOWFLAKE_PRIVATE_KEY_PATH (.env)")
    key = serialization.load_pem_private_key(pem_bytes, password=None)
    return key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


@st.cache_resource
def connection():
    missing = [k for k in ["SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_ROLE", "SNOWFLAKE_WAREHOUSE"]
               if not setting(k)]
    if missing:
        raise RuntimeError(f"missing settings: {', '.join(missing)} (set them in .env or Streamlit secrets)")
    return snowflake.connector.connect(
        account=setting("SNOWFLAKE_ACCOUNT"),
        user=setting("SNOWFLAKE_USER"),
        private_key=private_key_der(),
        role=setting("SNOWFLAKE_ROLE"),
        warehouse=setting("SNOWFLAKE_WAREHOUSE"),
        database=DB,
        client_session_keep_alive=True,
        # Keep the app in UTC regardless of the account default.
        session_parameters={"TIMEZONE": "UTC"},
    )


DB = setting("SNOWFLAKE_DATABASE", "STATIONEERS")
MARTS = f"{DB}.{setting('STATIONEERS_MARTS_SCHEMA', 'MARTS')}"
STAGING = f"{DB}.{setting('STATIONEERS_STAGING_SCHEMA', 'STAGING')}"
RAW = f"{DB}.RAW"


@st.cache_data(ttl=600, show_spinner=False)
def query(sql: str) -> pd.DataFrame:
    cur = connection().cursor()
    try:
        cur.execute(sql)
        df = cur.fetch_pandas_all()
    finally:
        cur.close()
    df.columns = [c.lower() for c in df.columns]
    # Snowflake hands small counts back as int8/int16 and decimals as Decimal objects;
    # widen everything numeric so arithmetic like 100 * positive can't overflow.
    for col in df.columns:
        if pd.api.types.is_bool_dtype(df[col]):
            continue
        if pd.api.types.is_integer_dtype(df[col]) or pd.api.types.is_float_dtype(df[col]):
            df[col] = df[col].astype("float64")
        elif df[col].dtype == object and df[col].map(lambda v: isinstance(v, Decimal)).any():
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    return df


def n(value) -> str:
    return "—" if value is None or pd.isna(value) else f"{int(round(value)):,}"


def insight(text: str) -> None:
    st.markdown(f"> **What this shows:** {text}")


def show(chart) -> None:
    """Render an Altair chart with the dark chart chrome (surface, hairline grid, recessive axes)."""
    st.altair_chart(
        chart.configure(background=SURFACE)
        .configure_view(stroke=None)
        .configure_axis(gridColor="#303030", domainColor="#474747", tickColor="#474747",
                        labelColor=INK_2, titleColor=INK_2, labelFontSize=12, titleFontSize=12)
        .configure_legend(labelColor=INK_2, titleColor=INK_2, labelFontSize=12),
        width="stretch",
        theme=None,  # use exactly these colours, not Streamlit's chart theme
    )


def wilson(positive: float, total: float, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a share, in percent. Stays sensible for small counts."""
    if not total:
        return (np.nan, np.nan)
    p = positive / total
    denom = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denom
    half = z * np.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denom
    return (100 * (centre - half), 100 * (centre + half))


@st.cache_data(show_spinner=False)
def permutation_test(a_total, a_positive, b_total, b_positive, rounds: int = 20_000, seed: int = 7):
    """Two-sided permutation tests between two groups of months.

    Shuffles which months count as group A, `rounds` times, and returns how often a random split
    gives a gap at least as large as the real one, for (median reviews per month, pooled % positive).
    """
    total = np.concatenate([a_total, b_total]).astype(float)
    positive = np.concatenate([a_positive, b_positive]).astype(float)
    k = len(a_total)
    perms = np.random.default_rng(seed).random((rounds, len(total))).argsort(axis=1)
    a, b = perms[:, :k], perms[:, k:]
    median_gaps = np.abs(np.median(total[a], axis=1) - np.median(total[b], axis=1))
    share_gaps = np.abs(positive[a].sum(1) / total[a].sum(1) - positive[b].sum(1) / total[b].sum(1))
    observed_median = abs(np.median(total[:k]) - np.median(total[k:]))
    observed_share = abs(positive[:k].sum() / total[:k].sum() - positive[k:].sum() / total[k:].sum())
    p_median = (np.sum(median_gaps >= observed_median - 1e-9) + 1) / (rounds + 1)
    p_share = (np.sum(share_gaps >= observed_share - 1e-12) + 1) / (rounds + 1)
    return float(p_median), float(p_share)


def evidence(p: float) -> str:
    """Plain-language strength of a p-value."""
    if p < 0.01:
        return "strong evidence"
    if p < 0.05:
        return "good evidence"
    if p < 0.10:
        return "weak evidence"
    return "no clear evidence"


try:
    store = query(f"select * from {MARTS}.FCT_DAILY_STORE order by snapshot_date desc limit 1")
    reviews = query(f"select * from {MARTS}.FCT_MONTHLY_REVIEWS order by review_month")
    news = query(f"select title, url, published_at, is_patch_notes from {STAGING}.STG_STEAM__NEWS")
    impact = query(f"select * from {MARTS}.FCT_PATCH_IMPACT order by release_date desc")
    achievements = query(f"select * from {MARTS}.DIM_ACHIEVEMENTS order by unlock_pct desc")
    hourly = query(f"select snapshot_hour, player_count from {STAGING}.STG_STEAM__PLAYER_COUNTS order by 1")
    daily = query(f"select * from {MARTS}.FCT_DAILY_PLAYERS order by activity_date")
    freshness = query(
        f"""select endpoint, max(fetched_at) as last_loaded, count(*) as api_calls
            from {RAW}.STEAM_API_RESPONSES group by 1 order by 1"""
    )
except Exception as exc:  # show the real reason rather than a stack trace mid-presentation
    st.error(f"Couldn't read Snowflake: {exc}")
    st.stop()

game = store.iloc[0] if not store.empty else None
reviews["review_month"] = pd.to_datetime(reviews["review_month"])
for flag in ["is_partial_month", "has_patch_history"]:
    reviews[flag] = reviews[flag].astype(bool)
news["published_at"] = pd.to_datetime(news["published_at"])
news["is_patch_notes"] = news["is_patch_notes"].astype(bool)
news["month"] = news["published_at"].dt.to_period("M").dt.to_timestamp()
patches = news[news["is_patch_notes"]]
full_months = reviews[~reviews["is_partial_month"]]
lifetime_total = reviews["total_reviews"].sum()
lifetime_pct = 100 * reviews["positive_reviews"].sum() / lifetime_total if lifetime_total else None


def headline_post(month: pd.Timestamp) -> str | None:
    """The most descriptive news title in a month: prefer named updates over hotfixes."""
    posts = news[news["month"] == month].sort_values("published_at")
    if posts.empty:
        return None
    named = posts[~posts["title"].str.contains("hotfix", case=False)]
    return (named if not named.empty else posts)["title"].iloc[0]


# ------------------------------------------------------------------ header
st.title("Stationeers on Steam")
st.caption(
    "Public Steam data collected by Airflow, modelled with dbt in Snowflake. "
    "Every number on this page is read live from the dbt marts."
)

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Lifetime Steam reviews", n(lifetime_total))
c2.metric("Positive (lifetime)", "—" if lifetime_pct is None else f"{lifetime_pct:.1f}%")
c3.metric("Players online now", n(hourly["player_count"].iloc[-1]) if not hourly.empty else "—")
c4.metric("Price", "—" if game is None else f"${game['sale_price']:.2f}",
          None if game is None or not game["is_on_sale"] else f"-{int(game['discount_pct'])}%")
c5.metric("Achievements", n(len(achievements)))

tab_reviews, tab_updates, tab_progress, tab_players, tab_pipe = st.tabs(
    ["📈 Reviews over time", "🛠️ Do updates matter?", "🏆 Player progression",
     "👥 Live players", "⚙️ Pipeline"]
)

# ------------------------------------------------------------------ 1. reviews over time
with tab_reviews:
    if reviews.empty:
        st.info("No review history loaded yet: the daily DAG fills it in.")
    else:
        st.subheader("Review volume by month, since launch")
        st.caption("Positive reviews above the line, negative below. The three busiest months are "
                   "labelled with that month's headline update.")
        mirrored = pd.concat([
            reviews.assign(kind="Positive", count=reviews["positive_reviews"]),
            reviews.assign(kind="Negative", count=-reviews["negative_reviews"]),
        ])
        top3 = full_months.nlargest(3, "total_reviews").assign(
            label=lambda d: d["review_month"].map(headline_post).fillna("")
        )
        first_month = reviews["review_month"].min()
        top3.loc[top3["review_month"] == first_month, "label"] = "Early access launch"
        # Chart labels use the short update name ("Respawn Update: ..." -> "Respawn Update").
        top3["short"] = top3["label"].str.split(":").str[0].str.strip()
        midpoint = first_month + (reviews["review_month"].max() - first_month) / 2
        top3["align"] = top3["review_month"].map(lambda m: "left" if m < midpoint else "right")
        hover = [alt.Tooltip("review_month:T", title="Month", format="%b %Y"),
                 alt.Tooltip("positive_reviews:Q", title="Positive", format=","),
                 alt.Tooltip("negative_reviews:Q", title="Negative", format=","),
                 alt.Tooltip("pct_positive:Q", title="% positive", format=".1f"),
                 alt.Tooltip("patches_released:Q", title="Patch notes that month")]
        bars = (
            alt.Chart(mirrored)
            .mark_bar(cornerRadiusEnd=4, stroke=SURFACE, strokeWidth=1)
            .encode(
                x=alt.X("review_month:T", title=None, axis=alt.Axis(format="%Y", tickCount="year")),
                y=alt.Y("count:Q", title="Reviews (negative below zero)",
                        axis=alt.Axis(labelExpr="abs(datum.value)")),
                color=alt.Color("kind:N", title=None,
                                scale=alt.Scale(domain=["Positive", "Negative"], range=[BLUE, ORANGE]),
                                legend=alt.Legend(orient="top")),
                tooltip=hover,
            )
        )
        labels = alt.layer(*[
            alt.Chart(top3[top3["align"] == side])
            .mark_text(align=side, dx=8 if side == "left" else -8, dy=-2, fontSize=12, color=INK)
            .encode(x="review_month:T", y="positive_reviews:Q", text="short:N")
            for side in ("left", "right") if (top3["align"] == side).any()
        ])
        show((bars + labels).properties(height=360))

        peak = top3.iloc[0]
        launch = reviews.iloc[0]
        insight(
            f"Stationeers launched in early access in **{launch['review_month']:%B %Y}** "
            f"({n(launch['total_reviews'])} reviews that month). Its busiest month ever came years later: "
            f"**{peak['review_month']:%B %Y}**, with **{n(peak['total_reviews'])} reviews, "
            f"{peak['pct_positive']:.0f}% positive**, the month of *{peak['label']}*. The game is getting "
            "*more* attention years after launch, and the spikes line up with named content updates."
        )
        st.caption("December spikes also overlap Steam's Winter Sale, which brings in new buyers. "
                   "Updates are often timed around it, so the two effects can't be fully separated.")

        # ---- share of positive reviews per year, with 95% confidence intervals
        st.subheader("Share of positive reviews, by year")
        st.caption("Each dot is one year's share of positive reviews. The whisker is its 95% confidence "
                   "interval: short means many reviews, so the number is solid. Dashed line: lifetime average. "
                   "\\* = partial year.")
        yearly = (
            reviews.assign(year=reviews["review_month"].dt.year)
            .groupby("year")
            .agg(positive=("positive_reviews", "sum"), total=("total_reviews", "sum"),
                 months=("review_month", "count"), partial=("is_partial_month", "any"))
            .reset_index()
        )
        yearly["pct"] = 100 * yearly["positive"] / yearly["total"]
        yearly[["lo", "hi"]] = [wilson(p, t) for p, t in zip(yearly["positive"], yearly["total"])]
        yearly["complete"] = (yearly["months"] == 12) & ~yearly["partial"]
        yearly["label"] = yearly["year"].astype(str) + np.where(yearly["complete"], "", "*")
        y_floor = float(np.floor(min(yearly["lo"].min(), lifetime_pct) / 5) * 5)

        x_year = alt.X("label:O", title=None, sort=None, axis=alt.Axis(labelAngle=0))
        year_scale = alt.Scale(domain=[y_floor, 100], zero=False)  # one scale shared by every layer
        y_pct = alt.Y("pct:Q", title="% positive", scale=year_scale)
        year_tip = [alt.Tooltip("label:N", title="Year"), alt.Tooltip("months:Q", title="Months covered"),
                    alt.Tooltip("total:Q", title="Reviews", format=","),
                    alt.Tooltip("pct:Q", title="% positive", format=".1f"),
                    alt.Tooltip("lo:Q", title="95% CI low", format=".1f"),
                    alt.Tooltip("hi:Q", title="95% CI high", format=".1f")]
        whiskers = alt.Chart(yearly).mark_rule(color=BLUE, strokeWidth=2).encode(
            x=x_year, y=alt.Y("lo:Q", scale=year_scale), y2="hi:Q", tooltip=year_tip)
        dots = alt.Chart(yearly).mark_circle(size=120, color=BLUE, opacity=1, stroke=SURFACE,
                                             strokeWidth=2).encode(x=x_year, y=y_pct, tooltip=year_tip)
        complete = yearly[yearly["complete"]]
        best, worst = complete.loc[complete["pct"].idxmax()], complete.loc[complete["pct"].idxmin()]
        callouts = yearly[yearly["year"].isin([best["year"], worst["year"]])]
        callout_text = alt.Chart(callouts).mark_text(dy=-12, color=INK, fontWeight="bold").encode(
            x=x_year, y="hi:Q", text=alt.Text("pct:Q", format=".1f"))
        avg = pd.DataFrame({"y": [lifetime_pct], "label": [f"Lifetime {lifetime_pct:.1f}%"],
                            "x": [yearly["label"].iloc[-1]]})
        avg_rule = alt.Chart(avg).mark_rule(color=INK_2, strokeDash=[6, 4], strokeWidth=1.5).encode(
            y=alt.Y("y:Q", scale=year_scale))
        avg_text = alt.Chart(avg).mark_text(align="right", dx=14, dy=14, color=INK_2).encode(
            x=alt.X("x:O", sort=None), y="y:Q", text="label:N")
        show((avg_rule + whiskers + dots + callout_text + avg_text).properties(height=320))

        clear_above = complete[complete["lo"] > lifetime_pct]["year"].tolist()
        clear_below = complete[complete["hi"] < lifetime_pct]["year"].tolist()
        insight(
            f"**{int(best['year'])}** was the best-received year on record: **{best['pct']:.1f}% positive** "
            f"(95% CI {best['lo']:.1f}–{best['hi']:.1f}%, from {n(best['total'])} reviews). "
            f"The weakest full year was **{int(worst['year'])}** at {worst['pct']:.1f}% "
            f"({worst['lo']:.1f}–{worst['hi']:.1f}%). "
            + (f"Years whose whole interval sits **above** the lifetime average: {', '.join(map(str, clear_above))}. "
               if clear_above else "")
            + (f"Whole interval **below** it: {', '.join(map(str, clear_below))}. " if clear_below else "")
            + "Where the intervals don't overlap the dashed line, the difference is real, not noise from a "
              "small number of reviews."
        )
        with st.expander("Show the data"):
            st.dataframe(
                yearly[["year", "months", "total", "positive", "pct", "lo", "hi"]].rename(columns={
                    "total": "reviews", "pct": "% positive", "lo": "95% CI low", "hi": "95% CI high"}),
                hide_index=True, column_config={c: st.column_config.NumberColumn(format="%.1f")
                                                for c in ["% positive", "95% CI low", "95% CI high"]})

# ------------------------------------------------------------------ 2. do updates matter?
with tab_updates:
    known = full_months[full_months["has_patch_history"]].copy()
    if known.empty:
        st.info("Needs both review history and news history; run the daily DAG.")
    else:
        order = ["With a patch", "Without a patch"]
        known["group"] = np.where(known["patches_released"] > 0, order[0], order[1])
        with_p, without_p = known[known["group"] == order[0]], known[known["group"] == order[1]]
        p_volume, p_sentiment = permutation_test(
            with_p["total_reviews"].to_numpy(), with_p["positive_reviews"].to_numpy(),
            without_p["total_reviews"].to_numpy(), without_p["positive_reviews"].to_numpy())
        med_with, med_without = with_p["total_reviews"].median(), without_p["total_reviews"].median()
        groups = known.groupby("group").agg(
            months=("review_month", "count"), positive=("positive_reviews", "sum"),
            total=("total_reviews", "sum"), median=("total_reviews", "median")).reset_index()
        groups["pct"] = 100 * groups["positive"] / groups["total"]
        groups[["lo", "hi"]] = [wilson(p, t) for p, t in zip(groups["positive"], groups["total"])]
        g = groups.set_index("group")

        span = f"{known['review_month'].min():%b %Y} – {known['review_month'].max():%b %Y}"
        m1, m2, m3 = st.columns(3)
        m1.metric("Typical month with a patch", f"{med_with:.0f} reviews",
                  f"{100 * (med_with / med_without - 1):+.0f}% vs without", delta_color="off")
        m2.metric("Typical month without a patch", f"{med_without:.0f} reviews")
        m3.metric("Months compared", f"{len(known)}", f"{len(with_p)} with · {len(without_p)} without",
                  delta_color="off")

        color = alt.Color("group:N", scale=alt.Scale(domain=order, range=[BLUE, ORANGE]), legend=None)
        left, right = st.columns([3, 2], gap="large")
        with left:
            st.subheader("More reviews?")
            st.caption(f"Each dot is one month ({span}). The black bar is the median, the typical month. "
                       "Log scale, so a few huge months don't flatten the rest.")
            known["jitter"] = np.random.default_rng(1).uniform(-1, 1, len(known))
            known["month_label"] = known["review_month"].dt.strftime("%b %Y")
            x_group = alt.X("group:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, labelFontSize=13))
            strip = alt.Chart(known).mark_circle(size=70, opacity=0.8, stroke=SURFACE, strokeWidth=1).encode(
                x=x_group, xOffset=alt.XOffset("jitter:Q", scale=alt.Scale(domain=[-6, 6])),
                y=alt.Y("total_reviews:Q", title="Reviews that month (log scale)",
                        scale=alt.Scale(type="log"), axis=alt.Axis(format=",.0f")),
                color=color,
                tooltip=[alt.Tooltip("month_label:N", title="Month"), alt.Tooltip("group:N", title="Group"),
                         alt.Tooltip("total_reviews:Q", title="Reviews", format=","),
                         alt.Tooltip("pct_positive:Q", title="% positive", format=".1f"),
                         alt.Tooltip("patches_released:Q", title="Patch notes")])
            groups["median_label"] = "median " + groups["median"].round().astype(int).astype(str)
            med_tick = alt.Chart(groups).mark_tick(color=INK, thickness=3, size=70).encode(
                x=alt.X("group:N", sort=order), y="median:Q")
            med_text = alt.Chart(groups).mark_text(align="left", dx=70, color=INK, fontWeight="bold").encode(
                x=alt.X("group:N", sort=order), y="median:Q", text="median_label:N")
            show((strip + med_tick + med_text).properties(height=340))
        with right:
            st.subheader("Better reviews?")
            st.caption("Share of positive reviews in each group. Whiskers are 95% confidence intervals.")
            pct_scale = alt.Scale(domain=[float(np.floor(groups["lo"].min() / 5) * 5), 100])
            x_pct = alt.X("pct:Q", title="% positive", scale=pct_scale)
            y_group = alt.Y("group:N", sort=order, title=None, axis=alt.Axis(labelFontSize=13))
            group_tip = [alt.Tooltip("group:N", title="Group"), alt.Tooltip("months:Q", title="Months"),
                         alt.Tooltip("total:Q", title="Reviews", format=","),
                         alt.Tooltip("pct:Q", title="% positive", format=".1f"),
                         alt.Tooltip("lo:Q", title="95% CI low", format=".1f"),
                         alt.Tooltip("hi:Q", title="95% CI high", format=".1f")]
            ci = alt.Chart(groups).mark_rule(strokeWidth=2).encode(
                y=y_group, x=alt.X("lo:Q", scale=pct_scale), x2="hi:Q", color=color, tooltip=group_tip)
            dot = alt.Chart(groups).mark_circle(size=160, opacity=1, stroke=SURFACE, strokeWidth=2).encode(
                y=y_group, x=x_pct, color=color, tooltip=group_tip)
            val = alt.Chart(groups).mark_text(dy=-16, color=INK, fontWeight="bold").encode(
                y=y_group, x="pct:Q", text=alt.Text("pct:Q", format=".1f"))
            show((ci + dot + val).properties(height=340))

        gap = g.loc[order[0], "pct"] - g.loc[order[1], "pct"]
        if p_volume < 0.05 and p_sentiment >= 0.10:
            verdict = "Patches bring activity, not a change of opinion. "
        elif p_volume < 0.05 and p_sentiment < 0.05:
            verdict = "Patch months differ in both how many people review and what they think. "
        else:
            verdict = ""
        insight(
            f"In the typical month **with a patch**, players wrote **{med_with:.0f} reviews**, against "
            f"**{med_without:.0f}** without one ({100 * (med_with / med_without - 1):+.0f}%). To check this "
            f"isn't luck, a permutation test shuffled the patch / no-patch labels 20,000 times: a gap at least this big "
            f"appears by chance **{100 * p_volume:.0f}% of the time** (p = {p_volume:.2f}), which is "
            f"**{evidence(p_volume)}** that patch months draw more reviews. Sentiment moves by "
            f"**{gap:+.1f} points** ({g.loc[order[0], 'pct']:.1f}% vs {g.loc[order[1], 'pct']:.1f}% positive, "
            f"p = {p_sentiment:.2f}): **{evidence(p_sentiment)}** that patches change *how much* players like "
            f"the game. {verdict}With only {len(known)} months this is a correlation, not proof that "
            "patches cause the spikes."
        )
        with st.expander("Show the data"):
            st.dataframe(
                known.sort_values("review_month")[["month_label", "group", "patches_released", "total_reviews",
                                                   "pct_positive"]]
                .rename(columns={"month_label": "month", "patches_released": "patch notes",
                                 "total_reviews": "reviews", "pct_positive": "% positive"}),
                hide_index=True)

        st.subheader("Update cadence")
        cadence = news.groupby(["month", "is_patch_notes"], as_index=False).size()
        cadence["kind"] = cadence["is_patch_notes"].map({True: "Patch notes", False: "Other news & updates"})
        kinds = ["Patch notes", "Other news & updates"]
        show(
            alt.Chart(cadence)
            .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, stroke=SURFACE, strokeWidth=1)
            .encode(
                x=alt.X("month:T", title=None, timeUnit="yearmonth"),
                y=alt.Y("size:Q", title="Posts", stack=True),
                color=alt.Color("kind:N", title=None, scale=alt.Scale(domain=kinds, range=[BLUE, ORANGE]),
                                legend=alt.Legend(orient="top")),
                tooltip=[alt.Tooltip("month:T", title="Month", format="%b %Y"),
                         alt.Tooltip("kind:N", title="Type"), alt.Tooltip("size:Q", title="Posts")],
            )
            .properties(height=240))
        if len(patches) > 1:
            gaps = patches["published_at"].sort_values().diff().dt.days.dropna()
            insight(
                f"The developers post a patch roughly **every {gaps.median():.0f} days** (median), "
                f"{len(patches)} patch notes in the last {len(news)} posts. The longest quiet stretch was "
                f"{gaps.max():.0f} days. Big content updates are announced as regular news posts, not "
                "patch notes, which is why the first tab labels months by their headline post."
            )
        st.caption("Steam's news API only returns the latest 100 posts, so this view starts in "
                   f"{news['published_at'].min():%B %Y}.")

        comparable = impact[impact["is_comparable"].astype(bool)]
        with st.expander("Player counts 7 days before vs after each patch"):
            if comparable.empty:
                st.write("Not available yet. Steam keeps no player-count history, so the pipeline "
                         "collects it hourly from now on. Patches released after about a week of "
                         "collection will show here automatically.")
            else:
                st.dataframe(comparable[["release_date", "title", "avg_players_7d_before",
                                         "avg_players_7d_after", "players_change_pct"]], hide_index=True)

# ------------------------------------------------------------------ 3. player progression
with tab_progress:
    if achievements.empty:
        st.info("No achievement data yet.")
    else:
        curve = achievements.reset_index(drop=True).assign(rank=lambda d: d.index + 1)
        top = curve.iloc[0]
        ultra = curve[curve["unlock_pct"] < 5]
        labels_by_name = dict(zip(curve["achievement_label"], curve["unlock_pct"]))
        furnace = ["Furnace Apprentice", "Furnace Journeyman", "Furnace Master"]
        furnace_kept = (100 * labels_by_name[furnace[-1]] / labels_by_name[furnace[0]]
                        if all(a in labels_by_name for a in furnace) and labels_by_name[furnace[0]] else None)

        t1, t2, t3 = st.columns(3)
        t1.metric("Never unlock even the easiest achievement", f"{100 - top['unlock_pct']:.0f}% of owners")
        t2.metric("Ultra rare achievements (under 5%)", f"{len(ultra)} of {len(curve)}")
        if furnace_kept is not None:
            t3.metric("Furnace Apprentices who reach Master", f"{furnace_kept:.0f}%")

        st.subheader("The drop-off curve: every achievement, most to least common")
        st.caption("Each point is one achievement, ranked by the share of all owners who unlocked it. "
                   "Dashed lines mark the rarity tiers.")
        tooltip = [alt.Tooltip("rank:Q", title="Rank"),
                   alt.Tooltip("achievement_label:N", title="Achievement"),
                   alt.Tooltip("unlock_pct:Q", title="Unlocked by (%)", format=".1f"),
                   alt.Tooltip("rarity_tier:N", title="Rarity")]
        x = alt.X("rank:Q", title="Achievement rank (1 = most common)",
                  scale=alt.Scale(domain=[1, len(curve)]))
        y = alt.Y("unlock_pct:Q", title="% of owners who unlocked it")
        area = alt.Chart(curve).mark_area(color=BLUE, opacity=0.1).encode(x=x, y=y)
        line = alt.Chart(curve).mark_line(color=BLUE, strokeWidth=2).encode(x="rank:Q", y="unlock_pct:Q")
        points = alt.Chart(curve).mark_circle(size=64, color=BLUE, opacity=1, stroke=SURFACE,
                                              strokeWidth=2).encode(x="rank:Q", y="unlock_pct:Q",
                                                                    tooltip=tooltip)
        tiers = pd.DataFrame({"y": [15, 5], "t": ["15%: rare below", "5%: ultra rare below"],
                              "x": [len(curve), len(curve)]})
        tier_rules = alt.Chart(tiers).mark_rule(color=INK_2, strokeDash=[6, 4], strokeWidth=1.5).encode(y="y:Q")
        tier_text = alt.Chart(tiers).mark_text(align="right", dy=-6, color=INK_2).encode(
            x="x:Q", y="y:Q", text="t:N")
        label_of = lambda d: d.assign(
            text=d["achievement_label"] + " · " + d["unlock_pct"].map("{:.1f}%".format))
        # Most common: up and to the right. First ultra-rare one: below-left, clear of the 5% line.
        mark_text = (
            alt.Chart(label_of(curve.head(1))).mark_text(align="left", dx=10, dy=-8, color=INK,
                                                       fontWeight="bold")
            .encode(x="rank:Q", y="unlock_pct:Q", text="text:N")
            + alt.Chart(label_of(ultra.head(1))).mark_text(align="right", dx=-10, dy=14, color=INK,
                                                         fontWeight="bold")
            .encode(x="rank:Q", y="unlock_pct:Q", text="text:N")
        )
        show((area + tier_rules + tier_text + line + points + mark_text).properties(height=340))

        half_point = curve[curve["unlock_pct"] < top["unlock_pct"] / 2]
        insight(
            f"Even the most common achievement, **{top['achievement_label']}**, is unlocked by only "
            f"**{top['unlock_pct']:.1f}%** of owners, so about **{100 - top['unlock_pct']:.0f}% of buyers never "
            f"reach even the easiest milestone**. By rank {int(half_point['rank'].iloc[0]) if not half_point.empty else '—'} "
            f"the share has halved, and **{len(ultra)} of {len(curve)}** achievements are ultra rare. "
            "Stationeers is a deep, hard survival-engineering sim: a small core plays it deeply, but most buyers "
            "drop off early, which points at the first hours (onboarding) as where players are lost."
        )

        # ---- progression chains: achievements that are steps of the same task
        chains = {
            "Smelting": furnace,
            "Survival": ["Mark Watney", "Still Mark Watney", "Why Is It Still Mark Watney"],
        }
        rows = []
        for chain, steps in chains.items():
            if all(s in labels_by_name for s in steps):
                first = labels_by_name[steps[0]]
                for i, s in enumerate(steps, start=1):
                    rows.append({"chain": chain, "step": i, "achievement": s, "unlock_pct": labels_by_name[s],
                                 "kept_pct": 100 * labels_by_name[s] / first if first else None})
        if rows:
            funnel = pd.DataFrame(rows)
            st.subheader("Progression chains: how many make it to the next step")
            st.caption("Some achievements are steps of the same task. The bars show the share of all owners at "
                       "each step; the tooltip shows how many of the first step's players are still there.")
            cols = st.columns(len(funnel["chain"].unique()), gap="large")
            for col, (chain, part) in zip(cols, funnel.groupby("chain", sort=False)):
                order_steps = part.sort_values("step")["achievement"].tolist()
                base = alt.Chart(part).encode(
                    y=alt.Y("achievement:N", sort=order_steps, title=None, axis=alt.Axis(labelLimit=220)),
                    x=alt.X("unlock_pct:Q", title="% of owners",
                            scale=alt.Scale(domain=[0, float(np.ceil(funnel["unlock_pct"].max() / 5) * 5)])),
                    tooltip=[alt.Tooltip("achievement:N", title="Achievement"),
                             alt.Tooltip("unlock_pct:Q", title="% of owners", format=".1f"),
                             alt.Tooltip("kept_pct:Q", title="% of step 1 still here", format=".0f")])
                bar = base.mark_bar(color=BLUE, size=22, cornerRadiusEnd=4)
                val = base.mark_text(align="left", dx=6, color=INK).encode(text=alt.Text("unlock_pct:Q", format=".1f"))
                with col:
                    kept = part["kept_pct"].iloc[-1]
                    st.markdown(f"**{chain}**: {kept:.0f}% of those who start reach the last step")
                    show((bar + val).properties(height=150))
            summary = "; ".join(
                f"**{c}**: {p['kept_pct'].iloc[-1]:.0f}% of players who earn *{p['achievement'].iloc[0]}* go on to "
                f"*{p['achievement'].iloc[-1]}*" for c, p in funnel.groupby("chain", sort=False))
            lost = 100 - funnel.groupby("chain")["kept_pct"].last()
            steps_lost = funnel.assign(
                drop=lambda d: 100 - 100 * d["unlock_pct"] / d.groupby("chain")["unlock_pct"].shift())
            worst_step = steps_lost.loc[steps_lost["drop"].idxmax()]
            insight(f"{summary}. Between **{lost.min():.0f}% and {lost.max():.0f}% of players who start a "
                    f"chain never finish it**. The steepest single step is reaching *{worst_step['achievement']}*: "
                    f"{worst_step['drop']:.0f}% of the players on the step before never get there.")
            st.caption("Steam doesn't say in which order a player unlocked achievements; the steps follow the "
                       "in-game progression their names describe.")

        st.caption("Steam's unlock rates count everyone who owns the game, including people who barely "
                   "played it, so absolute numbers are low for most games; the *shape* is the finding.")
        with st.expander("Show the data: all achievements"):
            st.dataframe(curve[["rank", "achievement_label", "unlock_pct", "rarity_tier"]].rename(columns={
                "achievement_label": "achievement", "unlock_pct": "% of owners", "rarity_tier": "rarity"}),
                hide_index=True)

# ------------------------------------------------------------------ 4. live players
with tab_players:
    st.subheader("Concurrent players (collected hourly)")
    if hourly.empty:
        st.info("No player counts yet: the hourly DAG hasn't loaded a valid sample.")
    else:
        show(
            alt.Chart(hourly)
            .mark_line(color=BLUE, strokeWidth=2, point=alt.OverlayMarkDef(size=64, color=BLUE))
            .encode(
                x=alt.X("snapshot_hour:T", title=None),
                y=alt.Y("player_count:Q", title="Players online", scale=alt.Scale(zero=True)),
                tooltip=[alt.Tooltip("snapshot_hour:T", title="Hour (UTC)", format="%b %d %H:00"),
                         alt.Tooltip("player_count:Q", title="Players", format=",")],
            )
            .properties(height=320))
        complete_days = int(daily["is_complete_day"].astype(bool).sum()) if not daily.empty else 0
        insight(
            f"Collecting since **{hourly['snapshot_hour'].min():%b %d, %H:00} UTC** "
            f"({len(hourly)} hourly samples, {complete_days} complete days). Steam doesn't publish "
            "player-count history, so this pipeline builds it. After a week it shows the daily rhythm "
            "and 7-day trend; after the next patch, it measures that patch's effect on players directly."
        )

# ------------------------------------------------------------------ 5. pipeline
with tab_pipe:
    st.subheader("Where the data comes from")
    st.markdown(
        "1. **Airflow** calls five public Steam APIs: player count *hourly*; store details, news, "
        "achievements and review history *daily at 06:00 UTC*.\n"
        "2. Each response lands untouched, as JSON, in **Snowflake** `RAW.STEAM_API_RESPONSES`.\n"
        "3. When the daily load finishes, Airflow runs **dbt**: staging views parse the JSON, mart tables "
        "answer the questions above, and 49 data tests must pass.\n"
        "4. This app reads the marts directly. Refreshing the page shows the latest data (cached 10 min)."
    )
    st.subheader("Data freshness")
    st.dataframe(freshness, hide_index=True)
    if game is not None:
        st.caption(f"Latest store snapshot: {game['snapshot_date']} · {game['app_name']} · "
                   f"{n(game['total_recommendations'])} recommendations · {n(game['dlc_count'])} DLCs")
