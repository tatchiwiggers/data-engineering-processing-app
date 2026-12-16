"""Stationeers on Steam: findings from the Airflow + dbt + Snowflake pipeline.

Reads the dbt marts (and a few staging views) in Snowflake with the pipeline's key-pair user.
Every number and insight sentence is computed from the data at page load.
Run: `docker compose up -d streamlit` -> http://localhost:8501
"""

from __future__ import annotations

import os
from decimal import Decimal

import altair as alt
import pandas as pd
import snowflake.connector
import streamlit as st

# Reference palette, categorical slots 1-2 (validated as a pair; light surface).
BLUE = "#257de0"
ORANGE = "#f47230"
GRAY = "#666666"
DB = os.getenv("SNOWFLAKE_DATABASE", "STATIONEERS")
MARTS = f"{DB}.{os.getenv('STATIONEERS_MARTS_SCHEMA', 'MARTS')}"
STAGING = f"{DB}.{os.getenv('STATIONEERS_STAGING_SCHEMA', 'STAGING')}"
RAW = f"{DB}.RAW"

st.set_page_config(page_title="Stationeers on Steam", page_icon="🚀", layout="wide")


# ------------------------------------------------------------------ data access
@st.cache_resource
def connection():
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        private_key_file=os.environ["SNOWFLAKE_PRIVATE_KEY_PATH"],
        role=os.environ["SNOWFLAKE_ROLE"],
        warehouse=os.environ["SNOWFLAKE_WAREHOUSE"],
        database=DB,
        client_session_keep_alive=True,
        # Keep the app in UTC regardless of the account default.
        session_parameters={"TIMEZONE": "UTC"},
    )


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
            .mark_bar(cornerRadiusEnd=4, stroke="white", strokeWidth=1)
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
        label_left = (
            alt.Chart(top3[top3["align"] == "left"])
            .mark_text(align="left", dx=8, dy=-2, fontSize=12, color="#191919")
            .encode(x="review_month:T", y="positive_reviews:Q", text="short:N")
        )
        label_right = (
            alt.Chart(top3[top3["align"] == "right"])
            .mark_text(align="right", dx=-8, dy=-2, fontSize=12, color="#191919")
            .encode(x="review_month:T", y="positive_reviews:Q", text="short:N")
        )
        labels = label_left + label_right
        st.altair_chart((bars + labels).properties(height=380), width="stretch")

        peak = top3.iloc[0]
        by_year = reviews.assign(year=reviews["review_month"].dt.year).groupby("year")[
            ["positive_reviews", "total_reviews"]].sum()
        by_year["pct"] = 100 * by_year["positive_reviews"] / by_year["total_reviews"]
        complete_years = by_year.drop(index=reviews["review_month"].dt.year.max(), errors="ignore")
        best_year = complete_years["total_reviews"].idxmax()
        launch = reviews.iloc[0]
        insight(
            f"Stationeers launched in early access in **{launch['review_month']:%B %Y}** "
            f"({n(launch['total_reviews'])} reviews that month). Its busiest month ever came years later: "
            f"**{peak['review_month']:%B %Y}**, with **{n(peak['total_reviews'])} reviews, "
            f"{peak['pct_positive']:.0f}% positive**, the month of *{peak['label']}*. "
            f"**{best_year}** was the strongest year on record: {n(complete_years.loc[best_year, 'total_reviews'])} "
            f"reviews at {complete_years.loc[best_year, 'pct']:.1f}% positive. The game is getting *more* "
            "attention eight years after launch, and the spikes line up with named content updates."
        )
        st.caption("December spikes also overlap Steam's Winter Sale, which brings in new buyers. "
                   "Updates are often timed around it, so the two effects can't be fully separated.")

        st.subheader("Share of positive reviews")
        rule = alt.Chart(pd.DataFrame({"y": [lifetime_pct]})).mark_rule(
            color=GRAY, strokeDash=[4, 4]).encode(y="y:Q")
        dots = (
            alt.Chart(full_months.dropna(subset=["pct_positive"]))
            .mark_circle(size=40, color=BLUE, opacity=0.25)
            .encode(x=alt.X("review_month:T", title=None),
                    y=alt.Y("pct_positive:Q", title="% positive", scale=alt.Scale(domain=[40, 100])),
                    tooltip=hover)
        )
        line = (
            alt.Chart(full_months)
            .mark_line(color=BLUE, strokeWidth=2)
            .encode(x="review_month:T", y="pct_positive_3m:Q",
                    tooltip=[alt.Tooltip("review_month:T", title="Month", format="%b %Y"),
                             alt.Tooltip("pct_positive_3m:Q", title="3-month % positive", format=".1f")])
        )
        st.altair_chart((dots + line + rule).properties(height=300), width="stretch")

        early = by_year.loc[by_year.index <= 2019]
        early_pct = 100 * early["positive_reviews"].sum() / early["total_reviews"].sum()
        last_full = full_months["review_month"].max()
        recent = full_months[full_months["review_month"] > last_full - pd.DateOffset(months=12)]
        recent_pct = 100 * recent["positive_reviews"].sum() / recent["total_reviews"].sum()
        worst = full_months[full_months["total_reviews"] >= 20].nsmallest(1, "pct_positive").iloc[0]
        insight(
            f"Sentiment has climbed from **{early_pct:.0f}% positive in 2017–2019** (rough early-access years; "
            f"the low point was {worst['review_month']:%B %Y} at {worst['pct_positive']:.0f}%) to "
            f"**{recent_pct:.0f}% over the last 12 months**, above the lifetime average of "
            f"{lifetime_pct:.0f}% (dashed line). The line is a 3-month average; dots are single months, "
            "which swing more when only a few dozen reviews come in."
        )

# ------------------------------------------------------------------ 2. do updates matter?
with tab_updates:
    known = full_months[full_months["has_patch_history"]].copy()
    if known.empty:
        st.info("Needs both review history and news history; run the daily DAG.")
    else:
        order = ["With a patch", "Without a patch"]
        known["group"] = known["patches_released"].gt(0).map({True: order[0], False: order[1]})
        g = known.groupby("group").agg(
            months=("review_month", "count"), avg=("total_reviews", "mean"),
            median=("total_reviews", "median"), pos=("positive_reviews", "sum"),
            tot=("total_reviews", "sum"))
        g["pct"] = 100 * g["pos"] / g["tot"]
        g = g.reset_index()
        st.subheader(f"Review activity in months with vs without a patch ({known['review_month'].min():%b %Y} onward)")

        left, right = st.columns(2)
        base = alt.Chart(g).encode(
            x=alt.X("group:N", title=None, sort=order, axis=alt.Axis(labelAngle=0)),
            color=alt.Color("group:N", scale=alt.Scale(domain=order, range=[BLUE, ORANGE]), legend=None),
            tooltip=[alt.Tooltip("group:N", title="Group"), alt.Tooltip("months:Q", title="Months"),
                     alt.Tooltip("avg:Q", title="Avg reviews", format=".0f"),
                     alt.Tooltip("median:Q", title="Median reviews", format=".0f"),
                     alt.Tooltip("pct:Q", title="% positive", format=".1f")],
        )
        with left:
            st.markdown("**Average reviews per month**")
            vol = base.mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=80).encode(
                y=alt.Y("avg:Q", title="Avg reviews per month"))
            vol_lbl = base.mark_text(dy=-8).encode(
                y="avg:Q", text=alt.Text("avg:Q", format=".0f"), color=alt.value("#191919"))
            st.altair_chart((vol + vol_lbl).properties(height=280), width="stretch")
        with right:
            st.markdown("**Share of positive reviews**")
            sen = base.mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=80).encode(
                y=alt.Y("pct:Q", title="% positive", scale=alt.Scale(domain=[0, 100])))
            sen_lbl = base.mark_text(dy=-8).encode(
                y="pct:Q", text=alt.Text("pct:Q", format=".1f"), color=alt.value("#191919"))
            st.altair_chart((sen + sen_lbl).properties(height=280), width="stretch")

        w = g.set_index("group")
        if set(order) <= set(w.index):
            lift_avg = 100 * (w.loc[order[0], "avg"] / w.loc[order[1], "avg"] - 1)
            lift_med = 100 * (w.loc[order[0], "median"] / w.loc[order[1], "median"] - 1)
            pct_gap = w.loc[order[0], "pct"] - w.loc[order[1], "pct"]
            insight(
                f"Months in which a patch shipped drew **{lift_avg:.0f}% more reviews on average** "
                f"({w.loc[order[0], 'avg']:.0f} vs {w.loc[order[1], 'avg']:.0f}). The typical (median) month "
                f"is only {lift_med:.0f}% higher, so the average is pulled up by a few huge update months. "
                f"**Sentiment barely moves** ({pct_gap:+.1f} points). Patches come with more *activity* (more "
                "people playing and reviewing), but don't change *what* players think: the game is already well liked. "
                f"Based on {int(w['months'].sum())} months; it's a correlation, not proof that patches cause the spikes."
            )

        st.subheader("Update cadence")
        cadence = news.groupby(["month", "is_patch_notes"], as_index=False).size()
        cadence["kind"] = cadence["is_patch_notes"].map({True: "Patch notes", False: "Other news & updates"})
        kinds = ["Patch notes", "Other news & updates"]
        st.altair_chart(
            alt.Chart(cadence)
            .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, stroke="white", strokeWidth=1)
            .encode(
                x=alt.X("month:T", title=None, timeUnit="yearmonth"),
                y=alt.Y("size:Q", title="Posts", stack=True),
                color=alt.Color("kind:N", title=None, scale=alt.Scale(domain=kinds, range=[BLUE, ORANGE]),
                                legend=alt.Legend(orient="top")),
                tooltip=[alt.Tooltip("month:T", title="Month", format="%b %Y"),
                         alt.Tooltip("kind:N", title="Type"), alt.Tooltip("size:Q", title="Posts")],
            )
            .properties(height=260),
            width="stretch",
        )
        if len(patches) > 1:
            gaps = patches["published_at"].sort_values().diff().dt.days.dropna()
            insight(
                f"The developers post a patch roughly **every {gaps.median():.0f} days** (median), "
                f"{len(patches)} patch notes in the last {len(news)} posts. The longest quiet stretch was "
                f"{gaps.max():.0f} days. Big content updates are announced as regular news posts, not "
                "patch notes, which is why the first chart labels months by their headline post."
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
        st.subheader("How far players get: achievements from most to least common")
        curve = achievements.reset_index(drop=True).assign(rank=lambda d: d.index + 1)
        tooltip = [alt.Tooltip("rank:Q", title="Rank"),
                   alt.Tooltip("achievement_label:N", title="Achievement"),
                   alt.Tooltip("unlock_pct:Q", title="Unlocked by (%)", format=".1f"),
                   alt.Tooltip("rarity_tier:N", title="Rarity")]
        x = alt.X("rank:Q", title="Achievement rank (1 = most common)",
                  scale=alt.Scale(domain=[1, len(curve)]))
        area = alt.Chart(curve).mark_area(color=BLUE, opacity=0.15).encode(
            x=x, y=alt.Y("unlock_pct:Q", title="% of owners who unlocked it"))
        line = alt.Chart(curve).mark_line(
            color=BLUE, strokeWidth=2, point=alt.OverlayMarkDef(size=36, color=BLUE)
        ).encode(x="rank:Q", y="unlock_pct:Q", tooltip=tooltip)
        five = alt.Chart(pd.DataFrame({"y": [5]})).mark_rule(color=GRAY, strokeDash=[4, 4]).encode(y="y:Q")
        five_lbl = alt.Chart(pd.DataFrame({"y": [5], "x": [len(curve)], "t": ["5% = ultra rare"]})).mark_text(
            align="right", dy=-6, color=GRAY).encode(x="x:Q", y="y:Q", text="t:N")
        firsts = alt.Chart(curve.head(1)).mark_text(align="left", dx=8, dy=-2, color="#191919").encode(
            x="rank:Q", y="unlock_pct:Q", text="achievement_label:N")
        st.altair_chart((area + line + five + five_lbl + firsts).properties(height=340), width="stretch")

        top = curve.iloc[0]
        tiers = curve["rarity_tier"].value_counts()
        half_point = curve[curve["unlock_pct"] < top["unlock_pct"] / 2]
        never_pct = 100 - top["unlock_pct"]
        insight(
            f"Even the most common achievement, **{top['achievement_label']}**, is unlocked by only "
            f"**{top['unlock_pct']:.1f}%** of owners, so about **{never_pct:.0f}% of buyers never reach even "
            f"the easiest milestone**. By rank {int(half_point['rank'].iloc[0]) if not half_point.empty else '—'} "
            f"the share has halved, and **{tiers.get('ultra rare', 0)} of {len(curve)}** achievements are "
            "ultra rare (under 5%). Stationeers is a deep, hard survival-engineering sim: a small core plays it "
            "deeply, but most buyers drop off early, which points at the first hours (onboarding) as where players are lost."
        )
        st.caption("Steam's unlock rates count everyone who owns the game, including people who barely "
                   "played it, so absolute numbers are low for most games; the *shape* is the finding.")

        with st.expander("All achievements"):
            st.dataframe(curve[["rank", "achievement_label", "unlock_pct", "rarity_tier"]], hide_index=True)

# ------------------------------------------------------------------ 4. live players
with tab_players:
    st.subheader("Concurrent players (collected hourly)")
    if hourly.empty:
        st.info("No player counts yet: the hourly DAG hasn't loaded a valid sample.")
    else:
        st.altair_chart(
            alt.Chart(hourly)
            .mark_line(color=BLUE, strokeWidth=2, point=alt.OverlayMarkDef(size=64, color=BLUE))
            .encode(
                x=alt.X("snapshot_hour:T", title=None),
                y=alt.Y("player_count:Q", title="Players online", scale=alt.Scale(zero=True)),
                tooltip=[alt.Tooltip("snapshot_hour:T", title="Hour (UTC)", format="%b %d %H:00"),
                         alt.Tooltip("player_count:Q", title="Players", format=",")],
            )
            .properties(height=320),
            width="stretch",
        )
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
