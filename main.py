from secret_keys import BOT_TOKEN, YANDEX_GEOCODER_KEY, YANDEX_STATIC_KEY, GEOCODER_URL, STATIC_URL
from texts import *

import asyncio
import logging
import re
from datetime import datetime, timezone, timedelta

import aiohttp

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, KeyboardButton, ReplyKeyboardMarkup,
    ErrorEvent, BufferedInputFile, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery,
)
from aiogram.utils.keyboard import ReplyKeyboardBuilder
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from db import init_db, insert_ticket, get_user_tickets, soft_delete_tickets, STATUS_MAP, CATEGORY_NAMES
from uk_info_db import init_uk_db, get_uk_info, get_uk_contacts, get_uk_hours, get_uk_services
from predict import predict_category, CATEGORY_NAMES_RU
from ratings_db import already_rated, init_ratings_db, save_rating

from deep_translator import GoogleTranslator

dp = Dispatcher()

STREET_RE = re.compile(r"^[а-яёА-ЯЁa-zA-Z][а-яёА-ЯЁa-zA-Z\s\-\.\№]{2,60}$")
HOUSE_RE = re.compile(r"^\d+[а-яА-Яa-zA-Z]?(?:\s*(?:к|корп|стр)\.?\s*\d+)?$")

MSK = timezone(timedelta(hours=3))
CITY = "Псков"
UK_ADDRESS = "Псков, улица Госпитальная, 9А"
GOOD_PRECISION = {"exact", "number", "near", "range"}
REQUEST_TIMEOUT = 10
MAP_TIMEOUT = 20


# ---------- общие помощники \ ошибки с котиками ----------

async def network_error(message: Message) -> None:
    await message.answer(NETWORK_ERROR)


async def get_cat_fact(max_length: int = 120) -> str | None:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                    CATS_FACT,
                    params={"max_length": max_length},
                    timeout=aiohttp.ClientTimeout(total=8),
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()

        fact = data.get("fact")
        if not fact:
            return None

        translated = await asyncio.to_thread(
            GoogleTranslator(source="auto", target="ru").translate, fact
        )
        return translated
    except (aiohttp.ClientError, asyncio.TimeoutError):
        logging.warning("Не удалось получить факт о котах")
        return None


async def network_error_with_fact(message: Message) -> None:
    fact = await get_cat_fact()
    if fact:
        await message.answer(
            f"😔 Ой, сервис временно недоступен. Уже чинимся!\n\n"
            f"🐱 Пока ждём — факт о котах: {fact}"
        )
    else:
        await message.answer(NETWORK_ERROR)


# ---------- геокодер ----------

_KIND_RE = re.compile(r"^(улица|проспект|бульвар|набережная|шоссе|переулок)\s+", re.IGNORECASE)


class GeocoderUnavailable(Exception):
    """Сеть недоступна или геокодер вернул ошибку."""


def clean_street_name(street: str) -> str:
    return _KIND_RE.sub("", street).strip()


def street_from_suggestion(suggestion: str) -> str:
    parts = suggestion.split(", ")
    return parts[-1] if len(parts) > 1 else suggestion


class Geocoder:
    def __init__(self, geocoder_key: str, static_key: str,
                 geocoder_url: str, static_url: str):
        self._geocoder_key = geocoder_key
        self._static_key = static_key
        self._geocoder_url = geocoder_url
        self._static_url = static_url

    async def _fetch_json(self, url: str, params: dict, timeout: float) -> dict:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                        url, params=params, timeout=aiohttp.ClientTimeout(total=timeout)
                ) as resp:
                    if resp.status != 200:
                        logging.warning("%s вернул статус %s", url, resp.status)
                        return {}
                    return await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logging.exception("Ошибка сети при запросе к %s: %s", url, e)
            raise GeocoderUnavailable() from e

    async def _fetch_bytes(self, url: str, params: dict, timeout: float) -> bytes | None:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                        url, params=params, timeout=aiohttp.ClientTimeout(total=timeout)
                ) as resp:
                    if resp.status != 200:
                        logging.warning("%s вернул статус %s", url, resp.status)
                        return None
                    if not resp.headers.get("Content-Type", "").startswith("image/"):
                        return None
                    return await resp.read()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            logging.exception("Ошибка загрузки данных с %s", url)
            return None

    async def geocode(self, query: str, kind: str | None = None) -> dict:
        params = {
            "apikey": self._geocoder_key,
            "geocode": query,
            "format": "json",
            "results": 1,
            "lang": "ru_RU",
        }
        if kind:
            params["kind"] = kind
        data = await self._fetch_json(self._geocoder_url, params, REQUEST_TIMEOUT)
        return data.get("response", {}).get("GeoObjectCollection", {})

    @staticmethod
    def _first_object(collection: dict) -> dict:
        members = collection.get("featureMember", [])
        return members[0].get("GeoObject", {}) if members else {}

    @staticmethod
    def _suggest(collection: dict) -> str | None:
        meta = collection.get("metaDataProperty", {}).get("GeocoderResponseMetaData", {})
        s = meta.get("suggest")
        if s and s.lower() == CITY.lower():
            return None
        return s

    async def check_street(self, street: str) -> tuple[str, str | None, str | None]:
        try:
            collection = await self.geocode(f"{CITY}, {street}", kind="street")
        except GeocoderUnavailable:
            return "network", None, None

        suggestion = self._suggest(collection)
        geo_object = self._first_object(collection)

        if not geo_object:
            return "street_error", None, None

        name = geo_object.get("name", "")

        if name.lower() == CITY.lower():
            return "street_error", None, None

        return "ok", suggestion, name

    async def check_house(self, street: str, house: str) -> tuple[str, str | None]:
        try:
            collection = await self.geocode(f"{CITY}, {street}, {house}")
        except GeocoderUnavailable:
            return "network", None
        suggestion = self._suggest(collection)
        geo_object = self._first_object(collection)
        if not geo_object:
            return "house_error", None
        meta = geo_object.get("metaDataProperty", {}).get("GeocoderMetaData", {})
        logging.info("Геокодер: precision=%s, адрес=%s", meta.get("precision"), meta.get("text"))
        return ("ok", None) if meta.get("precision") in GOOD_PRECISION else ("house_error", suggestion)

    async def get_coordinates(self, address: str) -> tuple[float, float] | None:
        try:
            collection = await self.geocode(address)
        except GeocoderUnavailable:
            return None
        pos = self._first_object(collection).get("Point", {}).get("pos", "")
        try:
            lon, lat = map(float, pos.split())
            return lon, lat
        except (ValueError, TypeError):
            return None

    async def get_static_map(self, points: list[tuple[float, float, str]]) -> bytes | None:
        if not self._static_key:
            logging.error("Не задан ключ Static API")
            return None
        params = {
            "apikey": self._static_key,
            "pt": "~".join(f"{lon},{lat},{style}" for lon, lat, style in points),
            "size": "650,450",
            "lang": "ru_RU",
        }
        return await self._fetch_bytes(self._static_url, params, MAP_TIMEOUT)


geo = Geocoder(YANDEX_GEOCODER_KEY, YANDEX_STATIC_KEY, GEOCODER_URL, STATIC_URL)


async def get_pskov_weather() -> str | None:
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": 57.816,
        "longitude": 28.334,
        "current": (
            "temperature_2m,relative_humidity_2m,"
            "precipitation,weather_code,wind_speed_10m"
        ),
        "timezone": "Europe/Moscow",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                    url,
                    params=params,
                    timeout=aiohttp.ClientTimeout(total=8)
            ) as response:
                if response.status != 200:
                    return None
                data = await response.json()

        current = data["current"]
        code = current["weather_code"]

        description = DESCRIPTIONS.get(code, "🌡 Переменная погода")
        wind_speed = current["wind_speed_10m"]

        if code in (0, 1, 2):
            advice = "😊 Отличная погода! Зонт не понадобится."
        elif code in (3, 45, 48):
            advice = "☁️ На улице пасмурно. Можно взять лёгкую куртку."
        elif code in (51, 53, 55, 61, 63, 65, 80, 81, 82):
            advice = "☔ Возможен дождь. Не забудьте взять зонт!"
        elif code in (71, 73, 75):
            advice = "❄️ На улице снег. Одевайтесь теплее!"
        elif code == 95:
            advice = "⛈ Гроза! Лучше переждать непогоду в помещении."
        else:
            advice = "🌡 Проверьте погоду перед выходом."

        if wind_speed < 20:
            wind_advice = "🍃 Ветер слабый, на улице комфортно."
        elif wind_speed < 40:
            wind_advice = "🌬 Ветрено, лучше надеть ветровку."
        else:
            wind_advice = "💨 Сильный ветер! Будьте осторожны на улице."

        return (
            "🌤 <b>Мы заботимся о своих клиентах, добираясь до нас не хотим чтобы попали под дождь, вот вам справка о погоде</b>\n\n"
            f"{description}\n"
            f"🌡 Температура: {current['temperature_2m']}°C\n"
            f"💧 Влажность: {current['relative_humidity_2m']}%\n"
            f"💨 Ветер: {wind_speed} км/ч\n"
            f"🌧 Осадки: {current['precipitation']} мм\n\n"
            f"💡 <b>Совет:</b> {advice}\n"
            f"{wind_advice}\n\n"
            "<i>Источник: Open-Meteo</i>"
        )

    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError):
        logging.warning("Не удалось получить погоду")
        return None

# ---------- клавиатуры ----------

def build(rows: list[list[str]]) -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    for row in rows:
        builder.row(*(KeyboardButton(text=text) for text in row))
    return builder.as_markup(resize_keyboard=True)


MAIN_MENU = build([
    ["📝 Подать заявку/Задать вопрос"],
    ["🔎 Статус заявки"],
    ["📍 Маршрут до УК"],
    ["🏢 Информация об УК"],
    ["❓ Часто задаваемые вопросы"],
    ["ℹ️ О боте"],
])

INPUT_MENU = build([[BACK_TO_MENU]])

CATEGORY_MENU = build([
    ["🔧 Коммунальные услуги и их перебои"],
    ["📄 Вопросы по квитанциям и начислениям"],
    ["🚨 Аварийные ситуации"],
    [BACK_TO_MENU],
])

YES_NO = build([["✅ Да", "❌ Нет"], [BACK_TO_MENU]])

SUMMARY_MENU = build([["✅ Всё верно", "✏️ Исправить"], [BACK_TO_MENU]])

EDIT_MENU = build([
    ["📍 Улица"],
    ["🏠 Дом"],
    ["🚪 Квартира"],
    ["📋 Описание"],
    [BACK_TO_MENU],
])

STATUS_MENU = build([
    ["📅 История"],
    ["🔀 Сортировать"],
    ["🗑 Очистить историю"],
    [BACK_TO_MENU],
])

SORT_MENU = build([
    ["🗂 По категориям"],
    ["📅 По дате"],
    ["🏷 По статусам"],
    [BACK],
    [BACK_TO_MENU],
])


def faq_categories_menu(faq: dict) -> ReplyKeyboardMarkup:
    return build([[category] for category in faq] + [[BACK_TO_MENU]])


def faq_questions_menu(faq: dict, category: str) -> ReplyKeyboardMarkup:
    return build(
        [[question] for question in faq[category]]
        + [["⬅️ К категориям"], [BACK_TO_MENU]]
    )


def category_select_menu(selected: set[str]) -> ReplyKeyboardMarkup:
    rows = []
    for label, table in CATEGORY_BUTTONS.items():
        prefix = "✅ " if table in selected else "   "
        rows.append([f"{prefix}{label}"])
    return build(rows + [["👁 Показать"], [BACK], [BACK_TO_MENU]])


# ---------- отзывы о работе бота ----------

FINAL_STATUS_LABELS = {"выполнена", "отклонена"}


def stars_keyboard(table: str, ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"{n}\u2b50", callback_data=f"rate:{table}:{ticket_id}:{n}")
        for n in range(1, 6)
    ]])


def is_final_status(t: dict) -> bool:
    return t["status"].strip().lower() in FINAL_STATUS_LABELS

# ---------- утилиты ----------

def status_label(code: str) -> str:
    return STATUS_MAP.get(code, f"❔ {code}")


def format_date(date_str: str) -> str:
    if not date_str:
        return ""
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return date_str


def parse_date(text: str) -> str | None:
    try:
        return datetime.strptime(text.strip(), "%d.%m.%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def format_ticket(t: dict) -> str:
    address = f"ул. {t['street']}, д. {t['house_number']}"
    if t.get("apartment_number"):
        address += f", кв. {t['apartment_number']}"
    return (
        f"🗂 Заявка №{t['id']} — {CATEGORY_NAMES.get(t['category'], t['category'])}\n"
        f"📍 Адрес: {address}\n"
        f"📅 Подана: {format_date(t['created_at'])} в {t['created_time']}\n"
        f"🏷 Статус: {status_label(t['status'])}"
    )


class TicketForm(StatesGroup):
    street = State()
    street_suggest = State()
    house = State()
    house_suggest = State()
    apartment = State()
    description = State()
    summary = State()
    edit_choice = State()
    category_suggest = State()


class StatusForm(StatesGroup):
    sort_choice = State()
    category_select = State()
    date_start = State()
    date_end = State()


class FAQForm(StatesGroup):
    question = State()


class UKRouteForm(StatesGroup):
    street = State()
    street_suggest = State()
    house = State()
    house_suggest = State()


# ---------- общие помощники ----------

async def network_errors(message: Message) -> None:
    await message.answer(NETWORK_ERROR)


async def show_tickets(message: Message, tickets: list[dict],
                       title: str = "", ask_rating: bool = False) -> None:
    if not tickets:
        await message.answer(f"{title}\n\n{HISTORY_EMPTY}", reply_markup=STATUS_MENU)
        return
    lines = [format_ticket(t) for t in tickets[:20]]
    header = f"{title}\n\n" if title else ""
    footer = (
        f"\n\nПоказано: {min(len(tickets), 20)} из {len(tickets)}"
        if len(tickets) > 20 else ""
    )
    await message.answer(header + "\n\n".join(lines) + footer, reply_markup=STATUS_MENU)

    if not ask_rating:
        return

    rated = already_rated(message.from_user.id, tickets)
    for t in tickets[:20]:
        if (t["category"], t["id"]) in rated:
            continue
        if not is_final_status(t):
            continue
        await message.answer(
            f"📋 Заявка №{t['id']} переведена в статус «{status_label(t['status'])}».\n\n"
            f"Удовлетворены ли решением вашей проблемы? Оцените работу бота:",
            reply_markup=stars_keyboard(t["category"], t["id"]),
        )


@dp.callback_query(F.data.startswith("rate:"))
async def cb_rate(call: CallbackQuery) -> None:
    try:
        _, table, ticket_id, stars = call.data.split(":")
        rating = int(stars)
        if not 1 <= rating <= 5:
            raise ValueError
    except ValueError:
        await call.answer("Не удалось сохранить оценку", show_alert=True)
        return

    saved = save_rating(table, int(ticket_id), call.from_user.id, rating)
    if saved:
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await call.message.answer(f"🙏 Спасибо за отзыв! Ваша оценка: {'⭐' * rating}")
        await call.answer()
    else:
        await call.answer("Отзыв по этой заявке уже сохранён", show_alert=True)


async def show_month_tickets(message: Message, user_id: int, ask_rating: bool = False) -> None:
    now = datetime.now(MSK)
    tickets = get_user_tickets(user_id, start_date=now.replace(day=1).strftime("%Y-%m-%d"))
    await show_tickets(message, tickets,
                       title=f"📋 Заявки за {now.strftime('%B %Y')}:", ask_rating=ask_rating)


def summary_text(data: dict) -> str:
    apartment = data.get("apartment_number") or "не указана"
    category = CATEGORY_NAMES.get(data["table"], data["table"])
    return (
        "📋 Проверьте заявку целиком:\n\n"
        f"🗂 Категория: {category}\n"
        f"📍 Улица: {data['street']}\n"
        f"🏠 Дом: {data['house_number']}\n"
        f"🚪 Квартира: {apartment}\n"
        f"📝 Описание: {data['description']}"
    )


async def go_summary(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.set_state(TicketForm.summary)
    await message.answer(summary_text(data) + "\n\nВсё верно?", reply_markup=SUMMARY_MENU)


async def back_to_menu_text(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(BACK_TO_MENU_TEXT, reply_markup=MAIN_MENU)

# ---------- меню и FAQ ----------

@dp.message(CommandStart())
async def command_start_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(WELCOME, reply_markup=MAIN_MENU)


@dp.message(Command("menu"))
async def menu_command(message: Message, state: FSMContext) -> None:
    await back_to_menu_text(message, state)


@dp.message(F.text == BACK_TO_MENU)
async def back_to_menu(message: Message, state: FSMContext) -> None:
    await back_to_menu_text(message, state)


@dp.message(F.text == "📝 Подать заявку/Задать вопрос")
async def start_ticket(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(ASK_CATEGORY, reply_markup=CATEGORY_MENU)


@dp.message(F.text == "ℹ️ О боте")
async def about(message: Message) -> None:
    await message.answer(ABOUT, reply_markup=MAIN_MENU)


@dp.message(F.text == "🔎 Статус заявки")
async def show_status(message: Message, state: FSMContext) -> None:
    await state.clear()
    await show_month_tickets(message, message.from_user.id, ask_rating=True)


@dp.message(F.text == "❓ Часто задаваемые вопросы")
async def show_faq(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("❓ Часто задаваемые вопросы\n\nВыберите категорию:",
                         reply_markup=faq_categories_menu(FAQ))


@dp.message(F.text.in_(FAQ.keys()))
async def faq_select_category(message: Message, state: FSMContext) -> None:
    await state.update_data(faq_category=message.text)
    await state.set_state(FAQForm.question)
    await message.answer(
        f"📂 Категория: {message.text}\n\nВыберите интересующий вас вопрос:",
        reply_markup=faq_questions_menu(FAQ, message.text),
    )


@dp.message(FAQForm.question, F.text == "⬅️ К категориям")
async def faq_back_to_categories(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Выберите категорию:", reply_markup=faq_categories_menu(FAQ))


@dp.message(FAQForm.question, F.text)
async def faq_answer(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    category = data.get("faq_category")

    if not category or category not in FAQ:
        await state.clear()
        await message.answer("Выберите категорию FAQ заново:", reply_markup=faq_categories_menu(FAQ))
        return

    answer = FAQ[category].get(message.text)
    if answer is None:
        await message.answer("Пожалуйста, выберите вопрос из списка:",
                             reply_markup=faq_questions_menu(FAQ, category))
        return

    await message.answer(f"❓ {message.text}\n\n💬 {answer}",
                         reply_markup=faq_questions_menu(FAQ, category))


# ---------- маршрут до УК ----------

@dp.message(F.text == "📍 Маршрут до УК")
async def start_uk_route(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(UKRouteForm.street)
    await message.answer(ASK_STREET_ROUTE, reply_markup=INPUT_MENU)


@dp.message(UKRouteForm.street, F.text == BACK_TO_MENU)
@dp.message(UKRouteForm.house, F.text == BACK_TO_MENU)
async def cancel_uk_route(message: Message, state: FSMContext) -> None:
    await back_to_menu_text(message, state)


async def after_route_street_confirmed(message: Message, state: FSMContext, street: str) -> None:
    await state.update_data(route_street=street)
    await state.set_state(UKRouteForm.house)
    await message.answer(ASK_HOUSE_ROUTE, reply_markup=INPUT_MENU)


@dp.message(UKRouteForm.street, F.text)
async def uk_route_street(message: Message, state: FSMContext) -> None:
    street = message.text.strip()
    if not STREET_RE.match(street):
        await message.answer(BAD_STREET_ROUTE, reply_markup=INPUT_MENU)
        return

    status, suggestion, real_street = await geo.check_street(street)

    if status == "network":
        await network_error_with_fact(message)
        return

    if status == "street_error":
        if suggestion:
            fixed = street_from_suggestion(suggestion)
            await state.update_data(route_suggestion=fixed)
            await state.set_state(UKRouteForm.street_suggest)
            await message.answer(
                f"❓ Вы написали «{street}». Возможно, вы имели в виду:\n"
                f"📍 «{fixed}»\n\nПодтверждаете?",
                reply_markup=YES_NO,
            )
        else:
            await message.answer(BAD_STREET_NOT_FOUND_ROUTE, reply_markup=INPUT_MENU)
        return

    if real_street:
        clean_real = clean_street_name(real_street)
        if clean_real.lower() != street.lower():
            await state.update_data(route_suggestion=clean_real)
            await state.set_state(UKRouteForm.street_suggest)
            await message.answer(
                f"❓ Вы написали «{street}». Найдено с исправлением:\n"
                f"📍 «{clean_real}»\n\nПодтверждаете?",
                reply_markup=YES_NO,
            )
            return

    await after_route_street_confirmed(message, state, clean_street_name(real_street or street))


@dp.message(UKRouteForm.street_suggest, F.text)
async def uk_route_street_suggest(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()

    if text == "✅ Да":
        await after_route_street_confirmed(message, state, data["route_suggestion"])
        return
    if text == "❌ Нет":
        await state.set_state(UKRouteForm.street)
        await message.answer("📍 Введите название улицы ещё раз:", reply_markup=INPUT_MENU)
        return
    await message.answer(BAD_YES_NO)


async def after_route_house_confirmed(message: Message, state: FSMContext, house: str) -> None:
    data = await state.get_data()
    home_address = f"{CITY}, {data['route_street']}, {house}"
    home_coords = await geo.get_coordinates(home_address)
    uk_coords = await geo.get_coordinates(UK_ADDRESS)
    await state.clear()

    if not home_coords or not uk_coords:
        await message.answer(MAP_UNAVAILABLE, reply_markup=MAIN_MENU)
        return

    map_bytes = await geo.get_static_map([
        (home_coords[0], home_coords[1], "pm2blm"),
        (uk_coords[0], uk_coords[1], "pm2rdm"),
    ])
    route_url = (
        "https://yandex.ru/maps/?rtext="
        f"{home_coords[1]},{home_coords[0]}~{uk_coords[1]},{uk_coords[0]}&rtt=auto"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Построить маршрут в Яндекс Картах", url=route_url)
    ]])
    caption = (
        f"📍 Ваш дом: {home_address}\n"
        f"🔴 Офис УК: {UK_ADDRESS}\n\n"
        "Ваш дом отмечен синим, офис УК — красным. "
        "Нажмите кнопку ниже, чтобы построить маршрут."
    )

    if map_bytes:
        await message.answer_photo(
            BufferedInputFile(map_bytes, filename="route_map.png"),
            caption=caption,
            reply_markup=keyboard
        )
    else:
        await message.answer(caption, reply_markup=keyboard)
    weather = await get_pskov_weather()
    if weather:
        await message.answer(weather)

    await message.answer("Выберите следующий раздел:", reply_markup=MAIN_MENU)


@dp.message(UKRouteForm.house, F.text)
async def uk_route_house(message: Message, state: FSMContext) -> None:
    house = message.text.strip()
    if not HOUSE_RE.match(house):
        await message.answer(BAD_HOUSE_ROUTE, reply_markup=INPUT_MENU)
        return

    data = await state.get_data()
    status, suggestion = await geo.check_house(data["route_street"], house)

    if status == "network":
        await network_error_with_fact(message)
        return

    if status == "house_error":
        if suggestion:
            await state.update_data(route_suggestion=suggestion)
            await state.set_state(UKRouteForm.house_suggest)
            await message.answer(
                "❓ Дом не нашёлся. Возможно, имелся в виду адрес:\n"
                f"📍 «{suggestion}»\n\nПодтверждаете?",
                reply_markup=YES_NO,
            )
        else:
            await message.answer(BAD_HOUSE_NOT_FOUND, reply_markup=INPUT_MENU)
        return

    await after_route_house_confirmed(message, state, house)


@dp.message(UKRouteForm.house_suggest, F.text)
async def uk_route_house_suggest(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()

    if text == "✅ Да":
        await after_route_house_confirmed(message, state, data["route_suggestion"].split(", ")[-1])
        return
    if text == "❌ Нет":
        await state.set_state(UKRouteForm.house)
        await message.answer("🏠 Введите номер дома ещё раз:", reply_markup=INPUT_MENU)
        return
    await message.answer(BAD_YES_NO)

# ---------- информация об УК ----------

@dp.message(F.text == "🏢 Информация об УК")
async def uk_information(message: Message, state: FSMContext) -> None:
    await state.clear()
    info = get_uk_info()
    if not info:
        await message.answer(UK_INFO_EMPTY, reply_markup=MAIN_MENU)
        return

    contact_text = "\n".join(
        f"• {item['title']}: {item['phone']}" for item in get_uk_contacts()
    ) or "Не указаны"
    hours_text = "\n".join(
        f"• {item['day']}: {item['hours']}" for item in get_uk_hours()
    ) or "График уточняйте по телефону"
    services_text = "\n".join(
        f"• {item['title']}" for item in get_uk_services()
    ) or "Информация уточняется"

    caption = (
        f"🏢 <b>{info['name']}</b>\n\n"
        f"📍 Адрес: {info['address']}\n"
        f"✉️ Почта: {info['email'] or 'не указана'}\n\n"
        f"☎️ <b>Телефоны</b>\n{contact_text}\n\n"
        f"🕒 <b>Режим работы</b>\n{hours_text}\n\n"
        f"🛠 <b>Направления работы</b>\n{services_text}"
    )

    coords = await geo.get_coordinates(info["address"])
    if coords:
        map_bytes = await geo.get_static_map([(coords[0], coords[1], "pm2rdm")])
        if map_bytes:
            await message.answer_photo(BufferedInputFile(map_bytes, filename="uk_map.png"),
                                       caption=caption, reply_markup=MAIN_MENU)
            return

    await message.answer(caption + f"\n\n{MAP_TEMP_UNAVAILABLE}", reply_markup=MAIN_MENU)


# ---------- история и сортировка ----------

@dp.message(F.text == "📅 История")
async def show_history(message: Message, state: FSMContext) -> None:
    await state.clear()
    await show_tickets(message, get_user_tickets(message.from_user.id), title="📋 Все заявки:")


@dp.message(F.text == "🗑 Очистить историю")
async def clear_history(message: Message, state: FSMContext) -> None:
    await state.clear()
    count = soft_delete_tickets(message.from_user.id)
    if count == 0:
        await message.answer(HISTORY_ALREADY_EMPTY, reply_markup=STATUS_MENU)
    else:
        await message.answer(HISTORY_CLEARED.format(count=count), reply_markup=STATUS_MENU)


@dp.message(F.text == "🔀 Сортировать")
async def start_sort(message: Message, state: FSMContext) -> None:
    await state.set_state(StatusForm.sort_choice)
    await message.answer("Выберите способ сортировки:", reply_markup=SORT_MENU)


@dp.message(StatusForm.sort_choice, F.text == "🗂 По категориям")
async def sort_by_category(message: Message, state: FSMContext) -> None:
    await state.set_state(StatusForm.category_select)
    await state.update_data(selected_categories=[])
    await message.answer(CATEGORY_SELECT_PROMPT,
                         reply_markup=category_select_menu(set()))


@dp.message(StatusForm.sort_choice, F.text == "🏷 По статусам")
async def sort_by_status(message: Message, state: FSMContext) -> None:
    tickets = get_user_tickets(message.from_user.id, sort_by="status")
    await state.clear()
    await show_tickets(message, tickets, title="🏷 Заявки по статусам:")


@dp.message(StatusForm.sort_choice, F.text == "📅 По дате")
async def sort_by_date(message: Message, state: FSMContext) -> None:
    await state.set_state(StatusForm.date_start)
    await message.answer(
        "📅 Введите дату начала периода (ДД.ММ.ГГГГ):\nНапример: 01.11.2026",
        reply_markup=INPUT_MENU,
    )


@dp.message(StatusForm.date_start, F.text)
async def f_date_start(message: Message, state: FSMContext) -> None:
    parsed = parse_date(message.text)
    if not parsed:
        await message.answer(BAD_DATE_FORMAT.format(example="01.11.2026"))
        return
    await state.update_data(start_date=parsed)
    await state.set_state(StatusForm.date_end)
    await message.answer(
        f"Начало: {message.text.strip()}\n\n📅 Введите дату конца периода (ДД.ММ.ГГГГ):",
        reply_markup=INPUT_MENU
    )


@dp.message(StatusForm.date_end, F.text)
async def f_date_end(message: Message, state: FSMContext) -> None:
    parsed = parse_date(message.text)
    if not parsed:
        await message.answer(BAD_DATE_FORMAT.format(example="16.11.2026"))
        return
    start = (await state.get_data())["start_date"]
    if parsed < start:
        await message.answer(DATE_END_BEFORE_START)
        return
    tickets = get_user_tickets(message.from_user.id, start_date=start,
                               end_date=parsed, sort_by="date")
    await state.clear()
    await show_tickets(message, tickets,
                       title=f"📅 Заявки с {format_date(start)} по {format_date(parsed)}:")


@dp.message(StatusForm.sort_choice, F.text == BACK)
async def sort_back(message: Message, state: FSMContext) -> None:
    await state.clear()
    await show_month_tickets(message, message.from_user.id)


@dp.message(StatusForm.category_select, F.text)
async def f_category_select(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()
    selected: set[str] = set(data.get("selected_categories", []))

    if text == "👁 Показать":
        if not selected:
            await message.answer(CATEGORY_SELECT_EMPTY,
                                 reply_markup=category_select_menu(selected))
            return
        tickets = get_user_tickets(message.from_user.id, sort_by="category",
                                   categories=list(selected))
        await state.clear()
        await show_tickets(message, tickets, title="🗂 Заявки по категориям:")
        return

    if text == BACK:
        await state.clear()
        await show_month_tickets(message, message.from_user.id)
        return

    for label, table in CATEGORY_BUTTONS.items():
        if text in (label, f"✅ {label}"):
            selected.symmetric_difference_update({table})
            await state.update_data(selected_categories=list(selected))
            await message.answer(CATEGORY_SELECT_PROMPT,
                                 reply_markup=category_select_menu(selected))
            return

    await message.answer(CATEGORY_SELECT_HINT, reply_markup=category_select_menu(selected))

# ---------- подача заявки ----------

for _text, _table in TABLE_MAP.items():
    @dp.message(F.text == _text)
    async def _start(message: Message, state: FSMContext, table=_table) -> None:
        await state.update_data(table=table)
        await state.set_state(TicketForm.street)
        await message.answer(ASK_STREET, reply_markup=INPUT_MENU)


async def after_street_confirmed(message: Message, state: FSMContext, street: str) -> None:
    data = await state.get_data()
    await state.update_data(street=street)

    if data.get("editing"):
        house = data.get("house_number")
        if house:
            status, _ = await geo.check_house(street, house)
            if status == "ok":
                await go_summary(message, state)
                return
            await state.update_data(house_number=None)
            await state.set_state(TicketForm.house)
            await message.answer(HOUSE_CHANGED, reply_markup=INPUT_MENU)
            return
        await state.set_state(TicketForm.house)
        await message.answer(ASK_HOUSE, reply_markup=INPUT_MENU)
        return

    await state.set_state(TicketForm.house)
    await message.answer(ASK_HOUSE, reply_markup=INPUT_MENU)


async def after_house_confirmed(message: Message, state: FSMContext, house: str) -> None:
    await state.update_data(house_number=house)
    if (await state.get_data()).get("editing"):
        await go_summary(message, state)
        return
    await state.set_state(TicketForm.apartment)
    await message.answer(ASK_APARTMENT, reply_markup=INPUT_MENU)


@dp.message(TicketForm.street, F.text)
async def f_street(message: Message, state: FSMContext) -> None:
    street = message.text.strip()
    if not STREET_RE.match(street):
        await message.answer(BAD_STREET)
        return

    await message.answer(CHECKING_STREET)
    status, suggestion, real_street = await geo.check_street(street)

    if status == "network":
        await network_error_with_fact(message)
        return

    if status == "street_error":
        if suggestion:
            fixed = street_from_suggestion(suggestion)
            await state.update_data(street=street, suggestion=fixed)
            await state.set_state(TicketForm.street_suggest)
            await message.answer(
                f"❓ Вы написали «{street}». Возможно, вы имели в виду:\n"
                f"📍 «{fixed}»\n\nПодтверждаете?",
                reply_markup=YES_NO,
            )
        else:
            await message.answer(BAD_STREET_NOT_FOUND)
        return

    if real_street:
        clean_real = clean_street_name(real_street)
        if clean_real.lower() != street.lower():
            await state.update_data(street=street, suggestion=clean_real)
            await state.set_state(TicketForm.street_suggest)
            await message.answer(
                f"❓ Вы написали «{street}». Найдено с исправлением:\n"
                f"📍 «{clean_real}»\n\nПодтверждаете?",
                reply_markup=YES_NO,
            )
            return

    await after_street_confirmed(message, state, street)


@dp.message(TicketForm.street_suggest, F.text)
async def f_street_suggest(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()

    if text == "✅ Да":
        await after_street_confirmed(message, state, data["suggestion"])
        return
    if text == "❌ Нет":
        await state.set_state(TicketForm.street)
        await message.answer("📍 Введите название улицы ещё раз:", reply_markup=INPUT_MENU)
        return

    await message.answer(BAD_YES_NO)


@dp.message(TicketForm.house, F.text)
async def f_house(message: Message, state: FSMContext) -> None:
    house = message.text.strip()
    if not HOUSE_RE.match(house):
        await message.answer(BAD_HOUSE)
        return

    data = await state.get_data()
    await message.answer(CHECKING_ADDRESS)
    status, suggestion = await geo.check_house(data["street"], house)

    if status == "network":
        await network_error_with_fact(message)
        return

    if status == "house_error":
        if suggestion:
            await state.update_data(house_number=house, suggestion=suggestion)
            await state.set_state(TicketForm.house_suggest)
            await message.answer(
                "❓ Дом не нашёлся. Возможно, имелся в виду адрес:\n"
                f"📍 «{suggestion}»\n\nПодтверждаете?",
                reply_markup=YES_NO,
            )
        else:
            await message.answer(BAD_HOUSE_NOT_FOUND)
        return

    await after_house_confirmed(message, state, house)


@dp.message(TicketForm.house_suggest, F.text)
async def f_house_suggest(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()

    if text == "✅ Да":
        await after_house_confirmed(message, state, data["suggestion"].split(", ")[-1])
        return
    if text == "❌ Нет":
        await state.set_state(TicketForm.house)
        await message.answer("🏠 Введите номер дома ещё раз:", reply_markup=INPUT_MENU)
        return

    await message.answer(BAD_YES_NO)


@dp.message(TicketForm.apartment, F.text)
async def f_apartment(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    if text != "0" and not text.isdigit():
        await message.answer(BAD_APARTMENT)
        return
    await state.update_data(apartment_number=text if text != "0" else None)

    if (await state.get_data()).get("editing"):
        await go_summary(message, state)
        return

    await state.set_state(TicketForm.description)
    await message.answer(ASK_DESCRIPTION, reply_markup=INPUT_MENU)


@dp.message(TicketForm.description, F.text)
async def f_description(message: Message, state: FSMContext) -> None:
    await state.update_data(description=message.text)
    data = await state.get_data()

    suggested, confidence = predict_category(message.text)
    if suggested and suggested != "other" and suggested != data["table"]:
        await state.update_data(suggested_category=suggested)
        await message.answer(
            f"🤖 Похоже, ваша проблема больше относится к категории\n"
            f"«{CATEGORY_NAMES_RU[suggested]}» (уверенность {confidence:.0%}).\n"
            f"Перенести заявку в эту категорию?",
            reply_markup=YES_NO,
        )
        await state.set_state(TicketForm.category_suggest)
        return

    await go_summary(message, state)


@dp.message(TicketForm.summary, F.text)
async def f_summary(message: Message, state: FSMContext) -> None:
    text = message.text.strip()

    if text == "✅ Всё верно":
        data = await state.get_data()
        ticket_id = insert_ticket(
            table=data["table"],
            user_id=message.from_user.id,
            street=data["street"],
            house_number=data["house_number"],
            apartment_number=data.get("apartment_number"),
            description=data["description"],
        )
        await state.clear()
        await message.answer(TICKET_REGISTERED.format(id=ticket_id), reply_markup=MAIN_MENU)
        return

    if text == "✏️ Исправить":
        await state.set_state(TicketForm.edit_choice)
        await message.answer("Что исправляем?", reply_markup=EDIT_MENU)
        return

    await message.answer(BAD_SUMMARY_CHOICE)


@dp.message(TicketForm.category_suggest, F.text == "✅ Да")
async def cat_suggest_yes(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.update_data(table=data["suggested_category"])
    await message.answer("Готово, категорию перенёс ✅")
    await go_summary(message, state)


@dp.message(TicketForm.category_suggest, F.text == "❌ Нет")
async def cat_suggest_no(message: Message, state: FSMContext) -> None:
    await message.answer("Хорошо, оставляю вашу категорию")
    await go_summary(message, state)


EDIT_TARGETS = {
    "📍 Улица": (TicketForm.street, ASK_STREET),
    "🏠 Дом": (TicketForm.house, ASK_HOUSE),
    "🚪 Квартира": (TicketForm.apartment, ASK_APARTMENT_SHORT),
    "📋 Описание": (TicketForm.description, ASK_DESCRIPTION_AGAIN),
}


@dp.message(TicketForm.edit_choice, F.text)
async def f_edit_choice(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    await state.update_data(editing=True)

    if text == BACK_TO_MENU:
        await state.clear()
        await message.answer(BACK_TO_MENU_TEXT, reply_markup=MAIN_MENU)
        return

    if text in EDIT_TARGETS:
        new_state, prompt = EDIT_TARGETS[text]
        await state.set_state(new_state)
        await message.answer(prompt, reply_markup=INPUT_MENU)
        return

    await message.answer(BAD_EDIT_CHOICE, reply_markup=EDIT_MENU)


@dp.message(TicketForm.street)
@dp.message(TicketForm.street_suggest)
@dp.message(TicketForm.house)
@dp.message(TicketForm.house_suggest)
@dp.message(TicketForm.apartment)
@dp.message(TicketForm.description)
@dp.message(TicketForm.summary)
@dp.message(TicketForm.edit_choice)
@dp.message(StatusForm.date_start)
@dp.message(StatusForm.date_end)
@dp.message(UKRouteForm.street)
@dp.message(UKRouteForm.street_suggest)
@dp.message(UKRouteForm.house)
@dp.message(UKRouteForm.house_suggest)
@dp.message(FAQForm.question)
async def not_text(message: Message) -> None:
    await message.answer(NOT_TEXT)


@dp.error()
async def errors_handler(event: ErrorEvent) -> bool:
    logging.exception("Ошибка при обработке апдейта: %s", event.exception,
                      exc_info=event.exception)
    if event.update.message:
        await event.update.message.answer(ERROR_GENERIC)
    return True


@dp.message()
async def fallback(message: Message) -> None:
    await message.answer(FALLBACK, reply_markup=MAIN_MENU)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    init_db()
    init_uk_db()
    init_ratings_db()
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
