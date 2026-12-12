# 🏙️ ТеплоБот — умный помощник управляющей компании (Псков)

Telegram-бот для жителей многоквартирных домов: подача заявок на ремонт,
отслеживание их статусов, построение маршрута до офиса УК и умная сортировка
обращений с помощью машинного обучения.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![aiogram](https://img.shields.io/badge/aiogram-3.x-green)
![SQLite](https://img.shields.io/badge/SQLite-✔-lightgrey)
![scikit-learn](https://img.shields.io/badge/scikit--learn-ML-orange)

## ✨ Возможности

- 📝 **Подача заявок и вопросов** — пошаговый диалог: категория → адрес → описание.
  Адрес проверяется через Яндекс.Геокодер, с подсказками («возможно, вы имели
  в виду…») и подтверждением исправлений.
- 🤖 **Умная категоризация** — после ввода описания модель на scikit-learn
  угадывает категорию проблемы и предлагает перенести заявку, если пользователь
  выбрал не ту категорию.
- 🔎 **Статус заявок** — история обращений, сортировка по категориям, датам и
  статусам, фильтр по периоду, мягкое удаление записей.
- 📍 **Маршрут до УК** — бот геокодирует адрес пользователя, показывает
  статическую карту с двумя точками (дом и офис УК) и кнопку построения
  маршрута в Яндекс Картах.
- 🌤 **Прогноз погоды** — перед выходом из дома бот присылает справку
  от Open-Meteo с советом, брать ли зонт.
- 🏢 **Информация об УК** — контакты, режим работы и направления работы
  из собственной базы.
- ❓ **FAQ** — структурированные ответы на частые вопросы по категориям.
- 😺 **Антистресс-режим** — если API временно недоступен, бот извиняется
  и подкидывает случайный факт о кошках: получает его из catfact.ninja
  и переводит на русский через deep-translator.

## 🏗 Архитектура

![Архитектура УК-Бота](diagram.jpg)

```mermaid
classDiagram
    direction TB

    %% ===== Логика =====

    class Geocoder {
        -geocoder_key: str
        -static_key: str
        -geocoder_url: str
        -static_url: str
        +geocode(query, kind) dict
        +check_street(street) tuple
        +check_house(street, house) tuple
        +get_coordinates(address) tuple
        +get_static_map(points) bytes
        -_fetch_json(url, params, timeout) dict
        -_fetch_bytes(url, params, timeout) bytes
        -_first_object(collection)\$ dict
        -_suggest(collection)$ str
    }

    class GeocoderUnavailable {
        <<Exception>>
        Сеть недоступна или ошибка геокодера
    }

    class TicketForm {
        <<StatesGroup>>
        street
        street_suggest
        house
        house_suggest
        apartment
        description
        summary
        edit_choice
        category_suggest
    }

    class StatusForm {
        <<StatesGroup>>
        sort_choice
        category_select
        date_start
        date_end
    }

    class UKRouteForm {
        <<StatesGroup>>
        street
        house
    }

    class FAQForm {
        <<StatesGroup>>
        question
    }

    class predict_module {
        <<module predict.py>>
        +predict_category(text) tuple
        CATEGORY_NAMES_RU : dict
    }

    class helper_functions {
        <<module main.py>>
        +get_cat_fact(max_length) str
        +network_error_with_fact(msg)
        +get_pskov_weather() str
        +show_tickets(...)
        +go_summary(...)
    }

    %% ===== Хранилище заявок =====

    class db_module {
        <<module db.py>>
        DB_PATH : str
        TABLES : tuple
        STATUS_MAP : dict
        CATEGORY_NAMES : dict
        CATEGORY_ORDER : dict
        STATUS_ORDER : dict
        +init_db()
        +insert_ticket(table, user_id, street, house, apartment, description) int
        +get_user_tickets(user_id, start_date, end_date, sort_by, categories) list
        +soft_delete_tickets(user_id) int
    }

    class utility_issues_x3 {
        <<таблица ×3>>
        id : INTEGER PK
        created_at : TEXT
        created_time : TEXT
        user_id : INTEGER
        street : TEXT
        house_number : TEXT
        apartment_number : TEXT
        description : TEXT
        status : TEXT
        deleted : INTEGER
    }
    note for utility_issues_x3 "Одна схема для трёх таблиц:
    utility_issues, billing_questions,
    emergency_situations.
    deleted = 1 — мягкое удаление"

    %% ===== Хранилище информации об УК =====

    class uk_info_db_module {
        <<module uk_info_db.py>>
        DB_PATH : Path
        +init_uk_db()
        +get_uk_info() dict
        +get_uk_contacts() list
        +get_uk_hours() list
        +get_uk_services() list
    }

    class uk_company {
        <<таблица>>
        id : INTEGER PK
        name : TEXT
        address : TEXT
        email : TEXT
        website : TEXT
    }

    class uk_contacts {
        <<таблица>>
        id : INTEGER PK
        title : TEXT
        phone : TEXT
    }

    class uk_working_hours {
        <<таблица>>
        id : INTEGER PK
        day : TEXT
        hours : TEXT
    }

    class uk_services {
        <<таблица>>
        id : INTEGER PK
        title : TEXT
        description : TEXT
    }

    %% ===== Связи =====

    Geocoder ..> GeocoderUnavailable : throws
    helper_functions ..> Geocoder : вызывает
    helper_functions ..> db_module : пишет и читает заявки
    helper_functions ..> uk_info_db_module : читает информацию об УК
    helper_functions ..> predict_module : классифицирует описание
    TicketForm ..> helper_functions : FSM
    StatusForm ..> helper_functions : FSM
    UKRouteForm ..> helper_functions : FSM
    FAQForm ..> helper_functions : FSM

    db_module *-- "3" utility_issues_x3 : управляет
    uk_info_db_module *-- uk_company
    uk_info_db_module *-- uk_contacts
    uk_info_db_module *-- uk_working_hours
    uk_info_db_module *-- uk_services
```



## 📂 Структура проекта

```
uk-bot/
├── main.py           # вся логика бота: FSM, обработчики, геокодер
├── db.py             # база заявок (SQLite)
├── uk_info_db.py     # база информации об управляющей компании
├── predict.py        # загрузка модели и категоризация текстов заявок
├── train_model.py    # обучение модели на датасете
├── dataset_uk.csv    # датасет обращений для обучения
├── model.pkl         # обученная ML-модель
├── texts.py          # все тексты сообщений бота
├── requirements.txt
├── README.md
├── data/             # материалы об актуальности проекта
└── statistics/       # статистические данные, обосновывающие актуальность
```

## 🛠 Технологии

| Технология        | Зачем                                             |
|-------------------|---------------------------------------------------|
| aiogram 3         | Telegram Bot API, FSM-состояния                   |
| aiohttp           | асинхронные запросы к геокодеру, картам и API     |
| scikit-learn      | классификация текста заявки по категориям         |
| SQLite (sqlite3)  | хранение заявок и информации об УК                |
| deep-translator   | перевод фактов о котах на русский                 |
| Яндекс.Геокодер   | проверка адресов и координаты                     |
| Яндекс Static API | статические карты с отметками                     |
| Open-Meteo        | прогноз погоды в Пскове                           |

## 📄 Лицензия

MIT
