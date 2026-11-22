from secret_keys import BOT_TOKEN, YANDEX_GEOCODER_KEY, GEOCODER_URL
from db import init_db, insert_ticket, get_user_tickets, soft_delete_tickets, STATUS_MAP, CATEGORY_NAMES
from uk_info_db import init_uk_db, get_uk_info, get_uk_contacts, get_uk_hours, get_uk_services
import asyncio
import logging
import re
import aiohttp
from datetime import datetime, timezone, timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import Message, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove, ErrorEvent, BufferedInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import ReplyKeyboardBuilder
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

dp = Dispatcher()

STREET_RE = re.compile(r"^[а-яёА-ЯЁa-zA-Z][а-яёА-ЯЁa-zA-Z\s\-\.\№]{2,60}$")
HOUSE_RE = re.compile(r"^\d+[а-яА-Яa-zA-Z]?(?:\s*(?:к|корп|стр)\.?\s*\d+)?$")
CITY = "Псков"
MSK = timezone(timedelta(hours=3))
GOOD_PRECISION = {"exact", "number", "near", "range"}
UK_NAME = "Управляющая компания «Союз»"
UK_ADDRESS = "Псков, улица Госпитальная, 9А"

TABLE_MAP = {
    "🔧 Коммунальные услуги и их перебои": "utility_issues",
    "📄 Вопросы по квитанциям и начислениям": "billing_questions",
    "🚨 Аварийные ситуации": "emergency_situations",
}

CATEGORY_BUTTONS = {
    "🔧 Коммунальные": "utility_issues",
    "📄 Квитанции": "billing_questions",
    "🚨 Аварийные": "emergency_situations",
}


FAQ = {
    "Управление домом": {
        "Какие обязанности выполняет УК?": "Управляющая компания обеспечивает надлежащее содержание общего имущества дома, организует уборку, техническое обслуживание, текущий ремонт, контролирует работу инженерных систем и взаимодействует с собственниками помещений.",

        "За что отвечает управляющая компания?": "УК отвечает за содержание общего имущества многоквартирного дома: подъездов, лестниц, крыши, подвалов, инженерных коммуникаций, фасада и придомовой территории в пределах установленной ответственности.",

        "В какие сроки УК обязана ответить на обращение?": "Срок рассмотрения зависит от характера обращения и применимых требований законодательства. Для письменных обращений граждан в предусмотренных законом случаях действует срок 30 дней. Аварийные заявки обрабатываются незамедлительно.",

        "Как узнать, кто обслуживает наш дом?": "Информацию можно найти в государственной информационной системе ЖКХ (ГИС ЖКХ), в платёжном документе или уточнить в администрации муниципального образования.",

    },

    "Оплата жилищно-коммунальных услуг": {
        "  Из чего складывается плата за содержание \n                                     жилья?": "Плата включает расходы на управление домом, содержание и обслуживание общего имущества, уборку, техническое обслуживание инженерных систем и другие предусмотренные договором работы и услуги.",

        "   Где посмотреть начисления за коммунальные \n                                      услуги?": "Начисления можно проверить в платёжной квитанции, личном кабинете управляющей компании, приложении банка или в соответствующих сервисах ГИС ЖКХ.",

        "Почему увеличилась сумма в квитанции?": "Причинами могут быть изменение тарифов, увеличение объёма потребления, изменение количества проживающих, проведение перерасчёта или появление дополнительных начислений. Для уточнения рекомендуем обратиться в расчётный отдел УК.",

        "Как передать показания счётчиков?": "Показания можно передать через личный кабинет, мобильное приложение, сайт УК, по телефону или иным способом, предусмотренным поставщиком коммунальной услуги.",

        "Что делать, если в квитанции обнаружена ошибка?": "Необходимо обратиться в расчётный отдел УК, предоставить номер лицевого счёта и документы или показания, подтверждающие ошибку. После проверки при наличии оснований будет выполнен перерасчёт.",
    },

    "Аварийные ситуации": {
        "Куда обращаться при аварии в доме?": "При аварийной ситуации необходимо немедленно позвонить в аварийно-диспетчерскую службу управляющей компании. Контактный номер обычно размещён на информационном стенде в подъезде и в квитанции.",

        "Что делать при прорыве трубы?": "Необходимо перекрыть воду, если это возможно и безопасно, предупредить соседей и незамедлительно вызвать аварийную службу УК. Не пытайтесь самостоятельно ремонтировать общедомовые коммуникации.",

        "Куда звонить при отсутствии отопления?": "Обратитесь в диспетчерскую службу управляющей компании. Специалисты зарегистрируют заявку, проверят работу системы отопления и установят причину отсутствия тепла.",

        "Что делать, если отключили воду?": "Уточните информацию о причинах отключения в УК или у поставщика коммунальной услуги. Если отключение не было запланировано, зарегистрируйте обращение в диспетчерской службе.",

        "Куда сообщить о запахе газа?": "Немедленно покиньте опасное помещение, не пользуйтесь электроприборами и открытым огнём. Позвоните по номеру 104 или 112 из безопасного места.",

        "Кто отвечает за устранение аварий?": "УК организует работу аварийно-диспетчерской службы и привлекает необходимые специализированные организации для устранения неисправностей общего имущества.",
    },

    "Отопление, вода и электричество": {
        "Когда начинается отопительный сезон?": "Начало отопительного сезона определяется органами местного самоуправления с учётом установленных температурных критериев и действующих правил предоставления коммунальных услуг.",

        "Почему батареи холодные?": "Причиной могут быть завоздушивание системы, неисправность оборудования, нарушения циркуляции теплоносителя или аварийная ситуация. Необходимо оставить заявку в УК для проверки.",

        "  Что делать, если из крана идёт холодная вода \n                              вместо горячей?": "Зафиксируйте проблему и обратитесь в диспетчерскую службу. Специалисты проверят параметры горячего водоснабжения и при необходимости организуют устранение неисправности.",

        "Почему отсутствует горячая вода?": "Причиной могут быть плановые ремонтные работы, профилактические отключения или авария на сетях. Информацию можно получить у УК или ресурсоснабжающей организации.",

        "Как узнать о плановом отключении воды?": "Информация размещается на сайте УК, информационных стендах, в приложении или направляется жильцам через доступные каналы уведомления.",

        "Что делать при слабом напоре воды?": "Проверьте, наблюдается ли проблема только в вашей квартире или во всём доме. Если проблема общая, обратитесь в УК для проверки давления в системе.",
    },
}
def status_label(code: str) -> str:
    return STATUS_MAP.get(code, f"❔ {code}")


def format_date(date_str: str) -> str:
    if not date_str:
        return ""
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d")
        return d.strftime("%d.%m.%Y")
    except ValueError:
        return date_str


def parse_date(text: str) -> str | None:
    try:
        d = datetime.strptime(text.strip(), "%d.%m.%Y")
        return d.strftime("%Y-%m-%d")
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


async def _geocode(query: str) -> tuple[dict | None, str | None]:
    params = {
        "apikey": YANDEX_GEOCODER_KEY,
        "geocode": query,
        "format": "json",
        "results": 1,
        "lang": "ru_RU",
    }
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession() as session:
            async with session.get(GEOCODER_URL, params=params, timeout=timeout) as resp:
                if resp.status != 200:
                    logging.warning("Геокодер вернул статус %s", resp.status)
                    return None, None
                data = await resp.json()

        collection = data.get("response", {}).get("GeoObjectCollection", {})
        meta = collection.get("metaDataProperty", {}).get("GeocoderResponseMetaData", {})
        suggestion = meta.get("suggest")
        logging.info(
            "Геокодер: запрос=%s, найдено=%s, suggest=%s",
            query, meta.get("found"), suggestion,
        )
        return data, suggestion
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logging.exception("Ошибка сети при геокодировании: %s", e)
        return None, None


def _street_from_suggestion(suggestion: str) -> str:
    parts = suggestion.split(", ")
    return parts[-1] if len(parts) > 1 else suggestion


async def check_street(street: str) -> tuple[str, str | None, str | None]:
    data, suggestion = await _geocode(f"{CITY}, {street}")
    if data is None:
        return "network_error", None, None
    features = data.get("response", {}).get("GeoObjectCollection", {}).get("featureMember", [])
    if not features:
        return "street_error", suggestion, None

    geo = features[0].get("GeoObject", {})
    real_street = geo.get("name", "")
    return "ok", suggestion, real_street


async def check_house(street: str, house: str) -> tuple[str, str | None]:
    data, suggestion = await _geocode(f"{CITY}, {street}, {house}")
    if data is None:
        return "network_error", None
    features = data.get("response", {}).get("GeoObjectCollection", {}).get("featureMember", [])
    if not features:
        return "house_error", suggestion

    meta = features[0].get("GeoObject", {}).get("metaDataProperty", {}).get("GeocoderMetaData", {})
    precision = meta.get("precision")
    logging.info("Геокодер: precision=%s, адрес=%s", precision, meta.get("text"))
    return ("ok", None) if precision in GOOD_PRECISION else ("house_error", suggestion)

async def get_coordinates(address: str) -> tuple[float, float] | None:
    data, _ = await _geocode(address)

    if not data:
        return None

    features = data.get("response", {}).get(
        "GeoObjectCollection", {}
    ).get("featureMember", [])

    if not features:
        return None

    pos = features[0].get("GeoObject", {}).get("Point", {}).get("pos", "")

    try:
        lon, lat = map(float, pos.split())
        return lon, lat
    except (ValueError, TypeError):
        return None


async def get_static_map(
    points: list[tuple[float, float, str]]
) -> bytes | None:

    if not YANDEX_GEOCODER_KEY:
        logging.error("Не задан ключ Static API")
        return None

    markers = "~".join(
        f"{lon},{lat},{style}" for lon, lat, style in points
    )

    params = {
        "apikey": YANDEX_GEOCODER_KEY,
        "pt": markers,
        "size": "650,450",
        "lang": "ru_RU",
    }

    try:
        timeout = aiohttp.ClientTimeout(total=20)

        async with aiohttp.ClientSession() as session:
            async with session.get(
                "https://static-maps.yandex.ru/v1",
                params=params,
                timeout=timeout
            ) as response:

                if response.status != 200:
                    logging.error(
                        "Ошибка Static API: %s",
                        response.status
                    )
                    return None

                content_type = response.headers.get("Content-Type", "")

                if not content_type.startswith("image/"):
                    return None

                return await response.read()

    except (aiohttp.ClientError, asyncio.TimeoutError):
        logging.exception("Ошибка загрузки карты")
        return None

class TicketForm(StatesGroup):
    street = State()
    street_suggest = State()
    house = State()
    house_suggest = State()
    apartment = State()
    description = State()
    summary = State()
    edit_choice = State()


class StatusForm(StatesGroup):
    sort_choice = State()
    category_select = State()
    date_start = State()
    date_end = State()

class FAQForm(StatesGroup):
    question = State()

class UKRouteForm(StatesGroup):
    street = State()
    house = State()

def main_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="📝 Подать заявку/Задать вопрос"))
    builder.row(KeyboardButton(text="🔎 Статус заявки"))
    builder.row(KeyboardButton(text="📍 Маршрут до УК"))
    builder.row(KeyboardButton(text="❓ Часто задаваемые вопросы"))
    builder.row(KeyboardButton(text="ℹ️ О боте"))
    return builder.as_markup(resize_keyboard=True)


def application_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="🔧 Коммунальные услуги и их перебои"))
    builder.row(KeyboardButton(text="📄 Вопросы по квитанциям и начислениям"))
    builder.row(KeyboardButton(text="🚨 Аварийные ситуации"))
    builder.row(KeyboardButton(text="⬅️ В меню"))
    return builder.as_markup(resize_keyboard=True)

def faq_categories_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    for category in FAQ.keys():
        builder.row(KeyboardButton(text=category))
    builder.row(KeyboardButton(text="⬅️ В меню"))
    return builder.as_markup(resize_keyboard=True)

def faq_questions_menu(category: str) -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    for question in FAQ[category].keys():
        builder.row(KeyboardButton(text=question))
    builder.row(KeyboardButton(text="⬅️ К категориям"))
    builder.row(KeyboardButton(text="⬅️ В меню"))
    return builder.as_markup(resize_keyboard=True)

def yes_no_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="✅ Да"), KeyboardButton(text="❌ Нет"))
    return builder.as_markup(resize_keyboard=True)


def summary_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="✅ Всё верно"), KeyboardButton(text="✏️ Исправить"))
    return builder.as_markup(resize_keyboard=True)


def edit_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="📍 Улица"))
    builder.row(KeyboardButton(text="🏠 Дом"))
    builder.row(KeyboardButton(text="🚪 Квартира"))
    builder.row(KeyboardButton(text="📋 Описание"))
    builder.row(KeyboardButton(text="⬅️ В меню"))
    return builder.as_markup(resize_keyboard=True)


def status_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="📅 История"))
    builder.row(KeyboardButton(text="🔀 Сортировать"))
    builder.row(KeyboardButton(text="🗑 Очистить историю"))
    builder.row(KeyboardButton(text="⬅️ В меню"))
    return builder.as_markup(resize_keyboard=True)


def sort_menu() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="🗂 По категориям"))
    builder.row(KeyboardButton(text="📅 По дате"))
    builder.row(KeyboardButton(text="🏷 По статусам"))
    builder.row(KeyboardButton(text="⬅️ Назад"))
    return builder.as_markup(resize_keyboard=True)


def category_select_menu(selected: set[str]) -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    for label, table in CATEGORY_BUTTONS.items():
        prefix = "✅ " if table in selected else "   "
        builder.row(KeyboardButton(text=f"{prefix}{label}"))
    builder.row(KeyboardButton(text="👁 Показать"))
    builder.row(KeyboardButton(text="⬅️ Назад"))
    return builder.as_markup(resize_keyboard=True)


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
    await message.answer(summary_text(data) + "\n\nВсё верно?", reply_markup=summary_menu())


async def after_street_confirmed(message: Message, state: FSMContext, street: str) -> None:
    data = await state.get_data()
    await state.update_data(street=street)

    if data.get("editing"):
        house = data.get("house_number")
        if house:
            status, _ = await check_house(street, house)
            if status == "ok":
                await go_summary(message, state)
                return
            await state.update_data(house_number=None)
            await state.set_state(TicketForm.house)
            await message.answer(
                "🏠 Так как улица изменилась, прежний дом больше не подходит.\n"
                "Введите номер дома (например, 12 или 12а):",
                reply_markup=ReplyKeyboardRemove(),
            )
            return
        await state.set_state(TicketForm.house)
        await message.answer("🏠 Номер дома (например, 12 или 12а):")
        return

    await state.set_state(TicketForm.house)
    await message.answer("🏠 Номер дома (например, 12 или 12а):")


async def after_house_confirmed(message: Message, state: FSMContext, house: str) -> None:
    data = await state.get_data()
    await state.update_data(house_number=house)

    if data.get("editing"):
        await go_summary(message, state)
        return

    await state.set_state(TicketForm.apartment)
    await message.answer("🚪 Номер квартиры (или «0» если не важно):")


async def show_tickets(message: Message, tickets: list[dict], title: str = "") -> None:
    if not tickets:
        await message.answer(
            f"{title}\n\nЗаявок не найдено.",
            reply_markup=status_menu(),
        )
        return

    lines = [format_ticket(t) for t in tickets[:20]]
    header = f"{title}\n\n" if title else ""
    footer = f"\n\nПоказано: {min(len(tickets), 20)} из {len(tickets)}" if len(tickets) > 20 else ""
    await message.answer(
        header + "\n\n".join(lines) + footer,
        reply_markup=status_menu(),
    )


@dp.message(CommandStart())
async def command_start_handler(message: Message) -> None:
    await message.answer(
        "Привет! Я ТеплоБот. Помогаю подать заявку в управляющую компанию "
        "и отследить её статус без звонков в диспетчерскую.\n\nВыберите действие:",
        reply_markup=main_menu(),
    )


@dp.message(F.text == "⬅️ В меню")
async def back_to_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Вы в главном меню. Выберите действие:", reply_markup=main_menu())


@dp.message(F.text == "📝 Подать заявку/Задать вопрос")
async def start_ticket(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Пожалуйста, выберите категорию:", reply_markup=application_menu())


@dp.message(F.text == "ℹ️ О боте")
async def about(message: Message) -> None:
    await message.answer("🔥 <b>ТеплоБот</b>\n\n"
        "ТеплоБот — помощник для взаимодействия с управляющей компанией.\n\n"
        "С помощью бота вы можете:\n"
        "📝 Подать заявку или задать вопрос;\n"
        "🔎 Проверить статус своих заявок;\n"
        "📅 Посмотреть историю обращений;\n"
        "❓ Найти ответы на часто задаваемые вопросы.\n\n"
        "📍 Бот помогает упростить подачу обращений "
        "и сделать взаимодействие с управляющей компанией удобнее.\n\n"
        "Выберите нужный раздел в главном меню.", reply_markup=main_menu())


@dp.message(F.text == "🔎 Статус заявки")
async def show_status(message: Message, state: FSMContext) -> None:
    await state.clear()
    now = datetime.now(MSK)
    month_start = now.replace(day=1).strftime("%Y-%m-%d")
    tickets = get_user_tickets(message.from_user.id, start_date=month_start)
    month_name = now.strftime("%B %Y")
    await show_tickets(message, tickets, title=f"📋 Заявки за {month_name}:")


@dp.message(F.text == "❓ Часто задаваемые вопросы")
async def show_faq(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "❓ Часто задаваемые вопросы\n\n"
        "Выберите категорию:",
        reply_markup=faq_categories_menu()
    )


@dp.message(F.text.in_(FAQ.keys()))
async def faq_select_category(message: Message, state: FSMContext):
    category = message.text
    await state.update_data(faq_category=category)
    await state.set_state(FAQForm.question)
    await message.answer(
        f"📂 Категория: {category}\n\nВыберите интересующий вас вопрос:",
        reply_markup=faq_questions_menu(category)
    )


@dp.message(FAQForm.question, F.text == "⬅️ К категориям")
async def faq_back_to_categories(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Выберите категорию:",
        reply_markup=faq_categories_menu()
    )


@dp.message(FAQForm.question, F.text)
async def faq_answer(message: Message, state: FSMContext):
    data = await state.get_data()
    category = data.get("faq_category")

    if not category or category not in FAQ:
        await state.clear()
        await message.answer(
            "Выберите категорию FAQ заново:",
            reply_markup=faq_categories_menu()
        )
        return

    question = message.text
    answer = FAQ[category].get(question)

    if answer is None:
        await message.answer(
            "Пожалуйста, выберите вопрос из списка:",
            reply_markup=faq_questions_menu(category)
        )
        return

    await message.answer(
        f"❓ {question}\n\n💬 {answer}",
        reply_markup=faq_questions_menu(category)
    )

@dp.message(F.text == "📍 Маршрут до УК")
async def start_uk_route(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(UKRouteForm.street)

    await message.answer(
        "Введите улицу, на которой находится ваш дом:",
        reply_markup=ReplyKeyboardRemove()
    )


@dp.message(UKRouteForm.street, F.text == "⬅️ В меню")
@dp.message(UKRouteForm.house, F.text == "⬅️ В меню")
async def cancel_uk_route(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Вы в главном меню. Выберите действие:",
        reply_markup=main_menu()
    )


@dp.message(UKRouteForm.street, F.text)
async def uk_route_street(message: Message, state: FSMContext):
    street = message.text.strip()

    if not STREET_RE.match(street):
        await message.answer("Введите корректное название улицы.")
        return

    status, suggestion, real_street = await check_street(street)

    if status == "network_error":
        await message.answer("Сервис проверки адресов временно недоступен.")
        return

    if status == "street_error":
        if suggestion:
            await message.answer(
                f"Возможно, вы имели в виду: "
                f"{_street_from_suggestion(suggestion)}. "
                "Введите название ещё раз:"
            )
        else:
            await message.answer(
                "Такую улицу в Пскове найти не удалось. "
                "Проверьте название и повторите ввод."
            )
        return

    clean_street = re.sub(
        r'^(улица|проспект|бульвар|набережная|шоссе)\s+',
        '',
        real_street or street,
        flags=re.IGNORECASE
    ).strip()

    await state.update_data(route_street=clean_street)
    await state.set_state(UKRouteForm.house)

    await message.answer("Введите номер дома:")


@dp.message(UKRouteForm.house, F.text)
async def uk_route_house(message: Message, state: FSMContext):
    house = message.text.strip()

    if not HOUSE_RE.match(house):
        await message.answer("Введите номер дома, например 12 или 12а.")
        return

    data = await state.get_data()
    street = data["route_street"]

    status, suggestion = await check_house(street, house)

    if status == "network_error":
        await message.answer("Сервис проверки адресов временно недоступен.")
        return

    if status == "house_error":
        text = "Не удалось подтвердить этот адрес."
        if suggestion:
            text += f"\nВозможно, вы имели в виду: {suggestion}."
        await message.answer(text + " Введите номер дома ещё раз:")
        return

    home_address = f"Псков, {street}, {house}"

    home_coords = await get_coordinates(home_address)
    uk_coords = await get_coordinates(UK_ADDRESS)

    await state.clear()

    if not home_coords or not uk_coords:
        await message.answer(
            "Не удалось получить координаты адреса для карты.",
            reply_markup=main_menu()
        )
        return

    map_bytes = await get_static_map([
        (home_coords[0], home_coords[1], "pm2blm"),
        (uk_coords[0], uk_coords[1], "pm2rdm"),
    ])

    route_url = (
        "https://yandex.ru/maps/?rtext="
        f"{home_coords[1]},{home_coords[0]}~"
        f"{uk_coords[1]},{uk_coords[0]}&rtt=auto"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Построить маршрут в Яндекс Картах",
                url=route_url
            )
        ]
    ])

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

    await message.answer(
        "Выберите следующий раздел:",
        reply_markup=main_menu()
    )

@dp.message(F.text == "🏢 Информация об УК")
async def uk_information(message: Message, state: FSMContext):
    await state.clear()

    info = get_uk_info()
    contacts = get_uk_contacts()
    hours = get_uk_hours()
    services = get_uk_services()

    if not info:
        await message.answer(
            "Информация об управляющей компании пока не заполнена.",
            reply_markup=main_menu()
        )
        return

    contact_text = "\n".join(
        f"• {item['title']}: {item['phone']}"
        for item in contacts
    ) or "Не указаны"

    hours_text = "\n".join(
        f"• {item['day']}: {item['hours']}"
        for item in hours
    ) or "График уточняйте по телефону"

    services_text = "\n".join(
        f"• {item['title']}"
        for item in services
    ) or "Информация уточняется"

    caption = (
        f"🏢 <b>{info['name']}</b>\n\n"
        f"📍 Адрес: {info['address']}\n"
        f"✉️ Почта: {info['email'] or 'не указана'}\n\n"
        f"☎️ <b>Телефоны</b>\n{contact_text}\n\n"
        f"🕒 <b>Режим работы</b>\n{hours_text}\n\n"
        f"🛠 <b>Направления работы</b>\n{services_text}"
    )

    coords = await get_coordinates(info["address"])

    if coords:
        map_bytes = await get_static_map([
            (coords[0], coords[1], "pm2rdm")
        ])

        if map_bytes:
            await message.answer_photo(
                BufferedInputFile(map_bytes, filename="uk_map.png"),
                caption=caption,
                reply_markup=main_menu()
            )
            return

    await message.answer(
        caption + "\n\nКарта временно недоступна.",
        reply_markup=main_menu()
    )

@dp.message(F.text == "📅 История")
async def show_history(message: Message, state: FSMContext) -> None:
    await state.clear()
    tickets = get_user_tickets(message.from_user.id)
    await show_tickets(message, tickets, title="📋 Все заявки:")


@dp.message(F.text == "🗑 Очистить историю")
async def clear_history(message: Message, state: FSMContext) -> None:
    await state.clear()
    count = soft_delete_tickets(message.from_user.id)
    if count == 0:
        await message.answer("История уже пуста.", reply_markup=status_menu())
    else:
        await message.answer(
            f"🗑 Удалено заявок: {count}\nОни больше не отображаются.",
            reply_markup=status_menu(),
        )


@dp.message(F.text == "🔀 Сортировать")
async def start_sort(message: Message, state: FSMContext) -> None:
    await state.set_state(StatusForm.sort_choice)
    await message.answer("Выберите способ сортировки:", reply_markup=sort_menu())


@dp.message(StatusForm.sort_choice, F.text == "🗂 По категориям")
async def sort_by_category(message: Message, state: FSMContext) -> None:
    await state.set_state(StatusForm.category_select)
    await state.update_data(selected_categories=[])
    await message.answer(
        "Выберите категории (нажмите для переключения):\n"
        "✅ — выбрано, пусто — не выбрано",
        reply_markup=category_select_menu(set()),
    )


@dp.message(StatusForm.category_select, F.text)
async def f_category_select(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()
    selected: set[str] = set(data.get("selected_categories", []))

    if text == "👁 Показать":
        if not selected:
            await message.answer("Выберите хотя бы одну категорию:", reply_markup=category_select_menu(selected))
            return
        tickets = get_user_tickets(
            message.from_user.id,
            sort_by="category",
            categories=list(selected),
        )
        await state.clear()
        await show_tickets(message, tickets, title="🗂 Заявки по категориям:")
        return

    if text == "⬅️ Назад":
        await state.clear()
        now = datetime.now(MSK)
        month_start = now.replace(day=1).strftime("%Y-%m-%d")
        tickets = get_user_tickets(message.from_user.id, start_date=month_start)
        month_name = now.strftime("%B %Y")
        await show_tickets(message, tickets, title=f"📋 Заявки за {month_name}:")
        return

    for label, table in CATEGORY_BUTTONS.items():
        if text == label or text == f"✅ {label}":
            if table in selected:
                selected.discard(table)
            else:
                selected.add(table)
            await state.update_data(selected_categories=list(selected))
            await message.answer(
                "Выберите категории (нажмите для переключения):\n"
                "✅ — выбрано, пусто — не выбрано",
                reply_markup=category_select_menu(selected),
            )
            return

    await message.answer("Выберите категорию или нажмите «👁 Показать»:", reply_markup=category_select_menu(selected))


@dp.message(StatusForm.sort_choice, F.text == "🏷 По статусам")
async def sort_by_status(message: Message, state: FSMContext) -> None:
    tickets = get_user_tickets(message.from_user.id, sort_by="status")
    await state.clear()
    await show_tickets(message, tickets, title="🏷 Заявки по статусам:")


@dp.message(StatusForm.sort_choice, F.text == "📅 По дате")
async def sort_by_date(message: Message, state: FSMContext) -> None:
    await state.set_state(StatusForm.date_start)
    await message.answer(
        "📅 Введите дату начала периода (ДД.ММ.ГГГГ):\n"
        "Например: 01.11.2026",
        reply_markup=ReplyKeyboardRemove(),
    )


@dp.message(StatusForm.date_start, F.text)
async def f_date_start(message: Message, state: FSMContext) -> None:
    parsed = parse_date(message.text)
    if not parsed:
        await message.answer("Неверный формат. Введите дату как ДД.ММ.ГГГГ, например 01.11.2026:")
        return

    await state.update_data(start_date=parsed)
    await state.set_state(StatusForm.date_end)
    await message.answer(
        f"Начало: {message.text.strip()}\n\n📅 Введите дату конца периода (ДД.ММ.ГГГГ):"
    )


@dp.message(StatusForm.date_end, F.text)
async def f_date_end(message: Message, state: FSMContext) -> None:
    parsed = parse_date(message.text)
    if not parsed:
        await message.answer("Неверный формат. Введите дату как ДД.ММ.ГГГГ, например 16.11.2026:")
        return

    data = await state.get_data()
    start = data["start_date"]

    if parsed < start:
        await message.answer("Дата конца раньше даты начала. Введите дату конца заново:")
        return

    tickets = get_user_tickets(
        message.from_user.id,
        start_date=start,
        end_date=parsed,
        sort_by="date",
    )
    await state.clear()
    title = f"📅 Заявки с {format_date(start)} по {format_date(parsed)}:"
    await show_tickets(message, tickets, title=title)


@dp.message(StatusForm.sort_choice, F.text == "⬅️ Назад")
async def sort_back(message: Message, state: FSMContext) -> None:
    await state.clear()
    now = datetime.now(MSK)
    month_start = now.replace(day=1).strftime("%Y-%m-%d")
    tickets = get_user_tickets(message.from_user.id, start_date=month_start)
    month_name = now.strftime("%B %Y")
    await show_tickets(message, tickets, title=f"📋 Заявки за {month_name}:")


for _text, _table in TABLE_MAP.items():
    @dp.message(F.text == _text)
    async def _start(message: Message, state: FSMContext, table=_table):
        await state.update_data(table=table)
        await state.set_state(TicketForm.street)
        await message.answer("📍 Улица, на которой Вы проживаете:", reply_markup=ReplyKeyboardRemove())


@dp.message(TicketForm.street, F.text)
async def f_street(message: Message, state: FSMContext) -> None:
    street = message.text.strip()
    if not STREET_RE.match(street):
        await message.answer("Похоже, это не название улицы. Введите ещё раз, например: Ленина")
        return

    await message.answer("🔎 Проверяю улицу...")
    status, suggestion, real_street = await check_street(street)

    if status == "network_error":
        await message.answer("⚠️ Сервис проверки адресов не отвечает. Попробуйте ещё раз позже:")
        return

    if status == "street_error":
        if suggestion:
            fixed = _street_from_suggestion(suggestion)
            await state.update_data(street=street, suggestion=fixed)
            await state.set_state(TicketForm.street_suggest)
            await message.answer(
                f"❓ Вы написали «{street}». Возможно, вы имели в виду:\n"
                f"📍 «{fixed}»\n\nПодтверждаете?",
                reply_markup=yes_no_menu(),
            )
        else:
            await message.answer("❌ Такая улица не нашлась на карте. Проверьте название и введите ещё раз:")
        return

    if real_street:
        clean_real = re.sub(
            r'^(улица|проспект|бульвар|набережная|шоссе|перевалок|перекрёсток)\s+',
            '', real_street, flags=re.IGNORECASE
        ).strip()
        if clean_real.lower() != street.lower():
            await state.update_data(street=street, suggestion=clean_real)
            await state.set_state(TicketForm.street_suggest)
            await message.answer(
                f"❓ Вы написали «{street}». Найдено с исправлением:\n"
                f"📍 «{clean_real}»\n\nПодтверждаете?",
                reply_markup=yes_no_menu(),
            )
            return

    await after_street_confirmed(message, state, street)


@dp.message(TicketForm.street_suggest)
async def f_street_suggest(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()

    if text == "✅ Да":
        await after_street_confirmed(message, state, data["suggestion"])
        return

    if text == "❌ Нет":
        await state.set_state(TicketForm.street)
        await message.answer("📍 Введите название улицы ещё раз:", reply_markup=ReplyKeyboardRemove())
        return

    await message.answer("Выберите «✅ Да» или «❌ Нет»:")


@dp.message(TicketForm.house, F.text)
async def f_house(message: Message, state: FSMContext) -> None:
    house = message.text.strip()
    if not HOUSE_RE.match(house):
        await message.answer("Номер дома должен начинаться с цифры, например «12» или «12а». Попробуйте ещё раз:")
        return

    data = await state.get_data()
    await message.answer("🔎 Проверяю адрес...")
    status, suggestion = await check_house(data["street"], house)

    if status == "network_error":
        await message.answer("⚠️ Сервис проверки адресов не отвечает. Попробуйте ещё раз позже:")
        return

    if status == "house_error":
        if suggestion:
            await state.update_data(house_number=house, suggestion=suggestion)
            await state.set_state(TicketForm.house_suggest)
            await message.answer(
                f"❓ Дом не нашёлся. Возможно, имелся в виду адрес:\n📍 «{suggestion}»\n\nПодтверждаете?",
                reply_markup=yes_no_menu(),
            )
        else:
            await message.answer("❌ Такой дом на этой улице не нашёлся. Введите номер дома ещё раз:")
        return

    await after_house_confirmed(message, state, house)


@dp.message(TicketForm.house_suggest)
async def f_house_suggest(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    data = await state.get_data()

    if text == "✅ Да":
        house = data["suggestion"].split(", ")[-1]
        await after_house_confirmed(message, state, house)
        return

    if text == "❌ Нет":
        await state.set_state(TicketForm.house)
        await message.answer("🏠 Введите номер дома ещё раз:", reply_markup=ReplyKeyboardRemove())
        return

    await message.answer("Выберите «✅ Да» или «❌ Нет»:")


@dp.message(TicketForm.apartment, F.text)
async def f_apartment(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    if text != "0" and not text.isdigit():
        await message.answer("Введите номер квартиры цифрами или «0»:")
        return
    await state.update_data(apartment_number=text if text != "0" else None)

    data = await state.get_data()
    if data.get("editing"):
        await go_summary(message, state)
        return

    await state.set_state(TicketForm.description)
    await message.answer("📋 Опишите проблему:")


@dp.message(TicketForm.description, F.text)
async def f_description(message: Message, state: FSMContext) -> None:
    await state.update_data(description=message.text)

    data = await state.get_data()
    if data.get("editing"):
        await go_summary(message, state)
        return

    await go_summary(message, state)


@dp.message(TicketForm.summary)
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
        await message.answer(
            f"✅ Заявка №{ticket_id} зарегистрирована!\n"
            f"Отслеживать статус можно в разделе «🔎 Статус заявки».",
            reply_markup=main_menu(),
        )
        return

    if text == "✏️ Исправить":
        await state.set_state(TicketForm.edit_choice)
        await message.answer("Что исправляем?", reply_markup=edit_menu())
        return

    await message.answer("Выберите «✅ Всё верно» или «✏️ Исправить»:")


@dp.message(TicketForm.edit_choice, F.text)
async def f_edit_choice(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    await state.update_data(editing=True)

    if text == "📍 Улица":
        await state.set_state(TicketForm.street)
        await message.answer("📍 Введите улицу заново:", reply_markup=ReplyKeyboardRemove())
        return
    if text == "🏠 Дом":
        await state.set_state(TicketForm.house)
        await message.answer("🏠 Введите номер дома заново:", reply_markup=ReplyKeyboardRemove())
        return
    if text == "🚪 Квартира":
        await state.set_state(TicketForm.apartment)
        await message.answer("🚪 Введите номер квартиры (или «0»):", reply_markup=ReplyKeyboardRemove())
        return
    if text == "📋 Описание":
        await state.set_state(TicketForm.description)
        await message.answer("📋 Опишите проблему заново:", reply_markup=ReplyKeyboardRemove())
        return
    if text == "⬅️ В меню":
        await state.clear()
        await message.answer("Вы в главном меню. Выберите действие:", reply_markup=main_menu())
        return

    await message.answer("Выберите, что исправить, кнопкой из списка:", reply_markup=edit_menu())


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
async def not_text(message: Message) -> None:
    await message.answer("Пожалуйста, используйте кнопки или введите текст.")


@dp.error()
async def errors_handler(event: ErrorEvent) -> bool:
    logging.exception(
        "Ошибка при обработке апдейта: %s", event.exception,
        exc_info=event.exception,
    )
    message = event.update.message
    if message:
        await message.answer("⚠️ Произошла ошибка. Попробуйте ещё раз позже.")
    return True


@dp.message()
async def fallback(message: Message):
    await message.answer("Не понял вас. Выберите действие из меню:", reply_markup=main_menu())


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    init_db()
    init_uk_db()
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
