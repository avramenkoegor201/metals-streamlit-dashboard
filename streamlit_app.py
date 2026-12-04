from datetime import timedelta
import streamlit as st
import pandas as pd
import plotly.express as px
import firebase_admin
from firebase_admin import credentials, db

# --- Налаштування сторінки ---
st.set_page_config(
    page_title="Аналітика ринку дорогоцінних металів",
    page_icon="🪙",
    layout="wide"
)

# --- Підключення до Firebase ---
def init_firebase():
    if not firebase_admin._apps:
        try:
            cred_dict = dict(st.secrets["firebase_credentials"])
            if "private_key" in cred_dict:
                cred_dict["private_key"] = cred_dict["private_key"].replace("\\n", "\n")

            cred = credentials.Certificate(cred_dict)
            db_url = st.secrets["FIREBASE_DB_URL"].strip()
            firebase_admin.initialize_app(cred, {"databaseURL": db_url})
        except Exception as e:
            st.error(f"Помилка ініціалізації Firebase: {e}")
            st.stop()

init_firebase()

# --- Завантаження та обробка даних ---
@st.cache_data(ttl=600)
def load_market_data():
    try:
        ref = db.reference("/market_data")
        raw_data = ref.get()
    except Exception as e:
        return pd.DataFrame(), f"Помилка запиту до Firebase: {e}"

    if not raw_data or not isinstance(raw_data, dict):
        return pd.DataFrame(), "Не вдалося отримати словник даних із вузла /market_data."

    df = pd.DataFrame.from_dict(raw_data, orient="index")
    df.index = pd.to_datetime(df.index, errors="coerce")
    df = df[df.index.notnull()].sort_index()

    # Приводимо всі числові колонки до типу float
    for col in df.columns:
        if col != "updated_at_utc":
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # Уніфікація назв металів: об'єднуємо історичні дані (AM/PM Fix) та актуальні дані з GitHub Actions
    unified_df = pd.DataFrame(index=df.index)

    metal_mapping = {
        "Gold": ["Gold", "Gold PM Fix", "Gold AM Fix"],
        "Silver": ["Silver", "Silver Fix"],
        "Platinum": ["Platinum", "Platinum PM Fix", "Platinum AM Fix"],
        "Palladium": ["Palladium", "Palladium PM Fix", "Palladium AM Fix"],
        "Rhodium": ["Rhodium"],
        "Iridium": ["Iridium"],
        "Ruthenium": ["Ruthenium"]
    }

    for metal_name, source_cols in metal_mapping.items():
        existing_cols = [c for c in source_cols if c in df.columns]
        if existing_cols:
            # Беремо перше доступне ненульове значення по рядку (пріоритет: актуальне -> PM Fix -> AM Fix)
            series = df[existing_cols[0]].copy()
            for extra_col in existing_cols[1:]:
                series = series.combine_first(df[extra_col])
            if series.notnull().any():
                unified_df[metal_name] = series

    if unified_df.empty:
        return pd.DataFrame(), f"Не знайдено даних по металах. Колонки в базі: {list(df.columns)}"

    return unified_df, None

df, error_msg = load_market_data()

# --- Інтерфейс Dashboard ---
st.title("🪙 Інформаційна панель: Котирування дорогоцінних металів")
st.markdown(
    "Інтерактивна візуалізація історичних та актуальних ринкових цін (USD / тройська унція) "
    "на основі хмарної бази даних **Firebase Realtime Database**."
)

if error_msg or df.empty:
    st.error(f"Не вдалося завантажити дані з Firebase. Деталі: {error_msg}")
    if st.button("🔄 Спробувати ще раз (очистити кеш)"):
        st.cache_data.clear()
        st.rerun()
    st.stop()

# --- Бічна панель (Sidebar) з фільтрами ---
st.sidebar.header("⚙️ Параметри відображення")

all_metals = list(df.columns)
default_metals = [m for m in ["Gold", "Silver", "Platinum"] if m in all_metals] or all_metals[:1]

selected_metals = st.sidebar.multiselect(
    "Оберіть метали для візуалізації:",
    options=all_metals,
    default=default_metals
)

min_date = df.index.min().date()
max_date = df.index.max().date()
default_start = max(min_date, max_date - timedelta(days=365 * 3))  # За замовчуванням останні 3 роки

date_range = st.sidebar.date_input(
    "Оберіть часовий проміжок:",
    value=(default_start, max_date),
    min_value=min_date,
    max_value=max_date
)

prev_days_count = st.sidebar.slider(
    "Кількість попередніх торгових днів для текстового звіту:",
    min_value=1,
    max_value=14,
    value=5
)

if st.sidebar.button("🔄 Оновити дані з бази"):
    st.cache_data.clear()
    st.rerun()

if not selected_metals:
    st.warning("⚠️ Будь ласка, оберіть хоча б один метал у меню ліворуч.")
    st.stop()

if isinstance(date_range, tuple) and len(date_range) == 2:
    start_date, end_date = date_range
else:
    st.info("Оберіть кінцеву дату часового проміжку.")
    st.stop()

mask = (df.index.date >= start_date) & (df.index.date <= end_date)
filtered_df = df.loc[mask, selected_metals].dropna(how="all")

# --- 1. Інтерактивний графік цін ---
st.subheader(f"📈 Динаміка цін з {start_date} по {end_date}")

plot_df = filtered_df.reset_index().rename(columns={"index": "Дата"})
plot_df_melted = plot_df.melt(id_vars="Дата", var_name="Метал", value_name="Ціна (USD)")
plot_df_melted = plot_df_melted.dropna(subset=["Ціна (USD)"])

fig = px.line(
    plot_df_melted,
    x="Дата",
    y="Ціна (USD)",
    color="Метал",
    markers=len(filtered_df) <= 60,
    template="plotly_white"
)

fig.update_layout(
    hovermode="x unified",
    xaxis_title="Дата",
    yaxis_title="Ціна за тройську унцію (USD)",
    legend_title="Метал",
    height=480
)

st.plotly_chart(fig, use_container_width=True)

st.divider()

# --- 2. Текстове відображення цін за N попередніх днів ---
st.subheader(f"📋 Ціни за останні {prev_days_count} доступних днів")

recent_df = df[selected_metals].dropna(how="all").tail(prev_days_count).sort_index(ascending=False)

for metal in selected_metals:
    metal_series = recent_df[metal].dropna()
    if metal_series.empty:
        continue

    st.markdown(f"#### 🔹 {metal}")

    cols = st.columns(min(len(metal_series), 5))
    prices_list = list(metal_series.items())

    for idx, (date_val, price) in enumerate(prices_list):
        date_str = date_val.strftime("%Y-%m-%d")
        delta_str = None
        if idx + 1 < len(prices_list):
            prev_price = prices_list[idx + 1][1]
            diff = price - prev_price
            delta_str = f"{diff:+.2f} USD"

        with cols[idx % 5]:
            st.metric(label=date_str, value=f"${price:,.2f}", delta=delta_str)

    text_lines = [
        f"- **{d.strftime('%Y-%m-%d')}**: `${p:,.2f}`"
        for d, p in prices_list
    ]
    st.markdown("\n".join(text_lines))
