# core/config


# --- Ставки ---
FUEL_PRICE_RUB_L = 60     # цена бензина руб\л
FUEL_CONSUMPTION_100KM = 10     # расход л\100км
TAXI_KM = 40    # тариф такси руб\км

CAR_PRICE = FUEL_PRICE_RUB_L*FUEL_CONSUMPTION_100KM/100

RATES = {
    "car": CAR_PRICE,
    "taxi": TAXI_KM,
}

DEFAULTS = {
    "people": 1,
    "with_children": False,
    "transport": "car",
    "interests": [],
    "month": None,
    "has_permit": False,
    "return_to_hub": True,
    "day_start_time": "09:00",
    "day_end_time": "20:00",
}


# --- Обязательные поля и допустимые значения ---
REQUIRED_FIELDS = ["days", "budget_rub", "start_hub_id"]
ALLOWED_TRANSPORT = ["car", "taxi"]
DAYS_RANGE = (1, 7)
TAGS = ["башни", "горы", "природа", "история", "музей", "религия", "с_детьми"]