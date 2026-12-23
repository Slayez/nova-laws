# Nova Laws — базы законов и правил Nova RP и RMRP

Офлайн-базы законодательства четырёх серверов:

- **Nova RP · Horizon** (ранее Nova SA) — законы и общие правила Nova RP;
- **Nova RP · Mirage** — законы сервера + общие правила Nova RP;
- **Nova RP · New Era** — законы сервера + общие правила Nova RP;
- **RMRP** — законы и правила проекта.

Репозиторий используется как источник данных для приложения
[**Law Helper**](https://github.com/Slayez/nova-helper): приложение проверяет
`bundle.json` на GitHub при запуске и каждые 30 минут, скачивает более свежий
бандл и ищет по нему локально, без интернета.

## Серверы и источники

| Сервер | Законы | Правила | Документов в бандле |
|---|---|---|---:|
| **Nova RP · Horizon** | [форум 1478](https://forum.nova-rp.com/forums/1478/), [1479](https://forum.nova-rp.com/forums/1479/) | [общие правила Nova, форум 893](https://forum.nova-rp.com/forums/893/) | 37 + 39 = **76** |
| **Nova RP · Mirage** | [форум 929](https://forum.nova-rp.com/forums/929/) | общие правила Nova (`rules/`) | 28 + 39 = **67** |
| **Nova RP · New Era** | [форум 1320](https://forum.nova-rp.com/forums/1320/) | общие правила Nova (`rules/`) | 33 + 39 = **72** |
| **RMRP** | [forum.rmrp.ru/forums/laws](https://forum.rmrp.ru/forums/laws/) | [общие правила 308](https://forum.rmrp.ru/forums/obschie-pravila-proekta.308/), [криминальные организации 309](https://forum.rmrp.ru/forums/pravila-kriminalnyx-organizacij.309/), [государственные организации 310](https://forum.rmrp.ru/forums/pravila-gosudarstvennyx.organizacij.310/) | 31 + 27 = **58** |

Общие правила Nova RP хранятся один раз в `rules/` и не дублируются в папках Mirage и New Era.
Их подмешивает сборщик бандлов при сборке.

## Состав репозитория

| Путь | Что внутри |
|---|---|
| `laws/*.md` | 37 законов Horizon: посты тем в Markdown |
| `rules/*.md`, `rules/meta.json` | 39 общих правил Nova RP |
| `meta.json` | метаданные законов Horizon `{ id, title, url, forum, file, posts, author, date, chars }` |
| `nova-mirage/laws/md/*.md`, `nova-mirage/laws/meta.json` | 28 законов Mirage |
| `nova-newera/laws/md/*.md`, `nova-newera/laws/meta.json` | 33 закона New Era |
| `rmrp/laws/md/*.md`, `rmrp/laws/meta.json` | 31 закон RMRP |
| `rmrp/rules/md/*.md`, `rmrp/rules/meta.json` | 27 правил RMRP (форумы 308, 309, 310) |
| `bundle.json` | Horizon: 76 документов (37 законов + 39 правил) |
| `nova-mirage/bundle.json` | Mirage: 67 документов (28 законов + 39 общих правил Nova) |
| `nova-newera/bundle.json` | New Era: 72 документа (33 закона + 39 общих правил Nova) |
| `rmrp/bundle.json` | RMRP: 58 документов (31 закон + 27 правил) |
| `index.md` | оглавление законов Horizon со ссылками на темы форума |
| `tools/make_bundle.py` | локальный сборщик только Horizon-бандла (для полной сборки используется `build_all_bundles.py`) |

`bundle.json` каждого сервера содержит:

```json
{
  "schema": 1,
  "repo": "https://github.com/Slayez/nova-laws",
  "generatedAt": "2026-12-23T14:21:45+03:00",
  "count": 76,
  "docs": [
    {
      "id": "411130",
      "kind": "laws",
      "section": "",
      "title": "Закон о статусе United States Secret Service [USSS]",
      "url": "https://forum.nova-rp.com/threads/411130/",
      "forum": "1478",
      "file": "laws/411130 - Закон о статусе United States Secret Service [USSS].md",
      "posts": 1,
      "author": "…",
      "date": "…",
      "chars": 12345,
      "markdown": "# …"
    }
  ]
}
```

Именно поле `generatedAt` сравнивает приложение: если на GitHub оно новее
локального, бандл скачивается и применяется. Все четыре бандла собираются с общим
`generatedAt` за один запуск. Текущий срез: **2026-12-23T14:21:45+03:00**.

Формат имени файла: `<id темы> - <название>.md`.

Каждый `.md` начинается с мета-блока:

```md
# Название закона

- Источник: https://forum.nova-rp.com/threads/411152/
- Автор: Jonny Makalister
- Дата: 2026-10-21T04:39:20+0300
- Постов: 3

---

## Автор (дата)

Текст поста…
```

Даты в `meta.json` — даты публикации/редакции темы на форуме.

## Как обновлять

Полное обновление всех четырёх серверов и обоих репозиториев — один запуск
`D:\ai\RP\update-laws.cmd`:

1. Opera GX с отдельным профилем и CDP-портом `9222` проходит JS-челлендж форума.
2. `tools\probe.py`, `tools\download.py`, `tools\build_index.py` — законы Horizon.
3. `tools\probe893.py`, `tools\collect893.py`, `tools\download_rules.py` — общие правила Nova RP.
4. Обновлённые законы Horizon и общие правила копируются в `nova-laws`.
5. `python tools\fetch_lawbase.py mirage newera rmrp` — законы Mirage (форум 929),
   законы New Era (форум 1320), законы и правила RMRP (forum.rmrp.ru).
   Mirage и New Era скачивают только свои законы (`rules: []` в конфиге), общие
   правила Nova не дублируются; RMRP качает только собственные 3 форума правил.
6. `python tools\clean_rules.py` и `python tools\build_all_bundles.py` — чистка правил
   и пересборка всех четырёх `bundle.json` в `nova-laws` и `law-helper/data/`.
7. `git commit` + `git push` в `nova-laws` и `law-helper`.

`fetch_lawbase.py` сам чистит служебные префиксы заголовков (`Закрыто «…»`, `Архив`
и т.п.), удаляет устаревшие `.md` после переименования темы и не сохраняет пустую
базу, если форум не отдал список тем или все загрузки упали.

Ручные команды для отдельных проектов:

```powershell
python tools\fetch_lawbase.py mirage newera rmrp
python tools\clean_rules.py
python tools\build_all_bundles.py
```

Каждый коммит — срез законодательства. Историю изменений конкретного документа
можно смотреть через:

```bash
git log -p -- "nova-mirage/laws/md/412286 - Закон о законотворчестве и Конгрессе штата San Andreas.md"
```

В приложении те же изменения показываются во вкладке «История».

## Особенности серверов

### Nova RP · Horizon

В Уголовном кодексе звёзды у статьи — это не «уровень розыска», а срок запрета на службу
в государственных структурах (ст. 4.13 УК):

| Звёзды | Запрет на госслужбу |
|---|---|
| `*` | 5 лет (5 дней) |
| `**` | 10 лет (10 дней) |
| `***` | 15 лет (15 дней) |
| `****` | 20 лет (20 дней) |
| `*****` | 27 лет (27 дней) |

Пересчёт срока лишения свободы:

- 1 месяц лишения свободы = 3 минуты;
- 1 год лишения свободы = 30 минут;
- КПЗ — до 30 минут;
- Федеральная тюрьма — до 50 минут.

### Nova RP · Mirage и New Era

Звёзды показывают приоритет розыска; сроки берутся только из явных OOC-диапазонов
в текстах статей. Валюта штрафов — `$`. Общие правила Nova RP берутся из `rules/`.

### RMRP

Звёзды — СПРП (система приоритезации розыска преступников, ПК РФ ст. 7.3),
1–6★. Валюта — рубли `₽`. Словесные сроки; в КоАП 1 игровой день = 1 реальная минута.
Вики на сервере отсутствует.

## Лицензия и источник

Тексты законов и правил принадлежат их авторам, администрации Nova RP и RMRP.
Репозиторий хранит публично доступные тексты для удобного офлайн-поиска.
