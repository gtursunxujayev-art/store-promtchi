"""Offer (terms) and privacy policy of the store, Uzbek and Russian."""

UPDATED = "14.12.2026"

OPERATOR = {
    "uz": "YaTT Tursunxöjayev Ğiyosiddin Abdulazizxon öğli",
    "ru": "ИП Турсунходжаев Гиёсиддин Абдулазизхон угли",
}
OPERATOR_DETAILS = {
    "reg": "6023489, 01.05.2024",
    "tin": "634517942",
    "address": {
        "uz": "Buxoro viloyati, Qoraköl tumani, Qoraköl, Uluğbek köçasi, 23-uy",
        "ru": "Бухарская область, Каракульский район, г. Каракуль, ул. Улугбека, 23",
    },
}

PAGES: dict[str, dict[str, dict]] = {
    "terms": {
        "uz": {
            "title": "Ommaviy oferta",
            "lead": "store.promtchi.uz dökonida raqamli mahsulotlar, kurslar, merç va oylik obunalarni sotib oliş şartlari.",
            "sections": [
                (
                    "1. Tomonlar",
                    [
                        "Sotuvçi: {operator}. Xaridor: dökonda röyxatdan ötgan va tölov qilgan şaxs. Tölov qiliş şu şartlarni qabul qiliş hisoblanadi.",
                    ],
                ),
                (
                    "2. Mahsulotlar",
                    [
                        "Raqamli mahsulotlar (promtlar, skillar, fayllar) va kurslar tölovdan keyin xaridorning kutubxonasida (store.promtchi.uz/account) oçiladi. Ular şaxsiy foydalaniş uçun; ularni qayta sotiş, tarqatiş yoki ommaga joylaş mumkin emas.",
                        "Merç (jismoniy mahsulotlar) xaridor körsatgan manzilga yetkaziladi. Yetkazib beriş narxi va muddati buyurtma paytida körsatiladi.",
                    ],
                ),
                (
                    "3. Narx va tölov",
                    [
                        "Narxlar mahsulot sahifasida sömda körsatilgan. Tölov Uzcard yoki Humo kartasi orqali Atmos tizimida, payment.promtchi.uz sahifasida qilinadi. Karta maʼlumotlari dökonga kelmaydi.",
                    ],
                ),
                (
                    "4. Oylik obuna",
                    [
                        "Obuna tanlangan tarifdagi mahsulotlarni tölangan oy davomida oçadi. Tölov har oy şu sanada kartadan avtomatik yeçiladi. Tölov ötmasa, bir neça kun içida qayta urinib köriladi; tölov tuşmasa, obuna töxtatiladi.",
                        "Avtotölovni kutubxonadagi «Avtotölovni öçiriş» tugmasi bilan istalgan payt öçiriş mumkin. Keyingi oy uçun pul yeçilmaydi, tölangan oy oxirigaça mahsulotlar oçiq qoladi.",
                    ],
                ),
                (
                    "5. Qaytariş",
                    [
                        "Raqamli mahsulot va kurs oçilgandan keyin pul qaytarilmaydi, agar fayl buzuq bölsa yoki tavsifga mos kelmasa va biz 5 iş kuni içida tuzata olmasak, bundan mustasno.",
                        "Merçni qonunçilikka muvofiq olingan kundan boşlab 10 kun içida, işlatilmagan holda qaytariş yoki almaştiriş mumkin. Nuqsonli mahsulot almaştiriladi yoki puli qaytariladi.",
                        "Pul tölov qilingan kartaga 30 kun içida qaytariladi.",
                    ],
                ),
                (
                    "6. Javobgarlik",
                    [
                        "Raqamli mahsulotlar «borligiça» beriladi. Sunʼiy intellekt xizmatlaridagi özgarişlar uçun javob bermaymiz. Javobgarligimiz tegişli buyurtma summasi bilan çeklanadi.",
                    ],
                ),
                (
                    "7. Boşqa şartlar",
                    [
                        "Şartlar özgarsa, yangi tahrir şu sahifada eʼlon qilinadi. Nizolar muzokara yöli bilan, kelişilmasa Özbekiston Respublikasi qonunlariga muvofiq hal qilinadi. Oxirgi tahrir: {updated}.",
                    ],
                ),
            ],
        },
        "ru": {
            "title": "Публичная оферта",
            "lead": "Условия покупки цифровых товаров, курсов, мерча и ежемесячных подписок в магазине store.promtchi.uz.",
            "sections": [
                (
                    "1. Стороны",
                    [
                        "Продавец: {operator}. Покупатель: лицо, зарегистрированное в магазине и оплатившее заказ. Оплата означает принятие этих условий.",
                    ],
                ),
                (
                    "2. Товары",
                    [
                        "Цифровые товары (промпты, скиллы, файлы) и курсы открываются после оплаты в библиотеке покупателя (store.promtchi.uz/ru/account). Они предназначены для личного использования; перепродавать, распространять и публиковать их нельзя.",
                        "Мерч (физические товары) доставляется по адресу, указанному покупателем. Стоимость и сроки доставки видны при оформлении заказа.",
                    ],
                ),
                (
                    "3. Цена и оплата",
                    [
                        "Цены указаны в сумах на странице товара. Оплата картой Uzcard или Humo через систему Atmos на странице payment.promtchi.uz. Данные карты не попадают в магазин.",
                    ],
                ),
                (
                    "4. Ежемесячная подписка",
                    [
                        "Подписка открывает товары выбранного тарифа на оплаченный месяц. Оплата списывается с карты автоматически каждый месяц в ту же дату. Если платёж не прошёл, мы пробуем ещё несколько дней; если оплата не поступит, подписка приостанавливается.",
                        "Автоплатёж можно отключить в любой момент кнопкой «Отключить автоплатёж» в библиотеке. За следующий месяц деньги не спишутся, товары остаются открытыми до конца оплаченного месяца.",
                    ],
                ),
                (
                    "5. Возврат",
                    [
                        "После открытия цифрового товара или курса деньги не возвращаются, кроме случаев, когда файл повреждён или не соответствует описанию и мы не исправили это за 5 рабочих дней.",
                        "Мерч можно вернуть или обменять в течение 10 дней со дня получения, если он не использовался, в соответствии с законодательством. Товар с браком заменяется или деньги возвращаются.",
                        "Деньги возвращаются на карту, с которой была оплата, в течение 30 дней.",
                    ],
                ),
                (
                    "6. Ответственность",
                    [
                        "Цифровые товары предоставляются «как есть». Мы не отвечаем за изменения в сервисах искусственного интеллекта. Наша ответственность ограничена суммой соответствующего заказа.",
                    ],
                ),
                (
                    "7. Прочее",
                    [
                        "При изменении условий новая редакция публикуется на этой странице. Споры решаются переговорами, а если договориться не удалось, по законодательству Республики Узбекистан. Последняя редакция: {updated}.",
                    ],
                ),
            ],
        },
    },
    "privacy": {
        "uz": {
            "title": "Maxfiylik siyosati",
            "lead": "Dökon qanday maʼlumotlarni oladi, nima uçun işlatadi va qanday himoya qiladi.",
            "sections": [
                ("1. Operator", ["Maʼlumotlar operatori: {operator}."]),
                (
                    "2. Qanday maʼlumotlar",
                    [
                        "Röyxatdan ötişda: ism, telefon raqam, email (ixtiyoriy) va parolning xeşi (parolning özi saqlanmaydi). Buyurtmada: sotib olingan mahsulotlar va merç uçun yetkazib beriş manzili. Tölov uçun: tölov tizimi bergan tölov identifikatori. Karta maʼlumotlari Atmos tizimiga kiritiladi va dökonga kelmaydi.",
                    ],
                ),
                (
                    "3. Nima uçun",
                    [
                        "Xaridlarni beriş, kutubxonani oçiş, buyurtmalarni yetkazib beriş, obuna tölovlarini hisobga oliş va yordam körsatiş uçun. Maʼlumotlarni sotmaymiz va reklama uçun bermaymiz.",
                    ],
                ),
                (
                    "4. Kimga beriladi",
                    [
                        "Faqat xizmat uçun zarur bölganda: payment.promtchi.uz va Atmos (tölov), yetkazib beriş xizmati (merç manzili), xosting provayderi. Qonun talab qilganda vakolatli organlarga.",
                    ],
                ),
                (
                    "5. Himoya va saqlaş",
                    [
                        "Maʼlumotlar himoyalangan ulaniş (HTTPS) orqali uzatiladi va zaxira nusxasi olinadigan bazada saqlanadi. Hisobni öçiriş uçun bizga yozing.",
                    ],
                ),
                ("6. Aloqa", ["Savollar uçun: {email}. Oxirgi tahrir: {updated}."]),
            ],
        },
        "ru": {
            "title": "Политика конфиденциальности",
            "lead": "Какие данные получает магазин, зачем и как их защищает.",
            "sections": [
                ("1. Оператор", ["Оператор персональных данных: {operator}."]),
                (
                    "2. Какие данные",
                    [
                        "При регистрации: имя, телефон, email (необязательно) и хеш пароля (сам пароль не хранится). В заказе: купленные товары и адрес доставки мерча. Для оплаты: идентификатор платежа от платёжной системы. Данные карты вводятся в системе Atmos и в магазин не попадают.",
                    ],
                ),
                (
                    "3. Зачем",
                    [
                        "Чтобы выдавать покупки, открывать библиотеку, доставлять заказы, учитывать платежи по подпискам и помогать покупателям. Мы не продаём данные и не передаём их для рекламы.",
                    ],
                ),
                (
                    "4. Кому передаются",
                    [
                        "Только когда это нужно для услуги: payment.promtchi.uz и Atmos (оплата), служба доставки (адрес для мерча), хостинг-провайдер. По требованию закона: уполномоченным органам.",
                    ],
                ),
                (
                    "5. Защита и хранение",
                    [
                        "Данные передаются по защищённому соединению (HTTPS) и хранятся в базе с резервными копиями. Чтобы удалить аккаунт, напишите нам.",
                    ],
                ),
                ("6. Контакты", ["Вопросы: {email}. Последняя редакция: {updated}."]),
            ],
        },
    },
}
