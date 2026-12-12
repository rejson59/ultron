# Ultron vs Brahma-Ai-Evo — audyt i plan

Audyt wykonany 2026-12-05 na `titechprabhasolutions/Brahma-Ai-Evo` (clone
`--depth 1`, 32 MB, 201 plików `.py`, 82 124 linii). Nie oceniam zamiaru ani
marketingu — czytam kod i sprawdzam, co jest realnie podłączone.

## Wnioski w trzech zdaniach

Brahma ma **~6× więcej kodu i ~12× więcej modułów operacyjnych** (system,
sieć, urządzenia, biuro, media), ale większość to cienkie wrappery wokół OS-a,
a decyzje podejmuje regexami — nie ma pętli narzędziowej. Ultron ma mniejszą
powierzchnię, ale **głębsze mechanizmy**: prawdziwy sandbox (AST + RLIMIT),
pętla tool-calling, healer z rollbackiem, undo stack, permisje z revoke.
Brahma wygrywa na **szerokości integracji i UX-ie desktopowym**; Ultron wygrywa
na **bezpieczeństwie, weryfikacji i samorozwoju**.

## Metryki (zmierzone, nie z README)

| | Ultron | Brahma |
|---|---|---|
| Pliki `.py` | 64 | 201 |
| Linie `.py` | 13 244 | 82 124 |
| Testy | 322 (5 skip), `pytest-timeout` 120 s | 32 pliki, 948 asercji |
| CI | 3 OS × test + 3 OS × build + release | 2 workflow (build, windows-checks) |
| Lint | ruff (F,E9) w CI | brak |
| Moduły `core/` | 24 | 43 (3 sieroty: `audio_devices`, `skill_discovery`, `updater_ota`) |
| Tool-calling LLM | tak (`agent._build_tools`, 41 narzędzi + MCP) | tylko Gemini Live w `main.py`; reszta regex |

## Co Brahma ma, a Ultron nie

Uporządkowane po **wartości**, nie po kolejności w ich repo.

### 1. Planer DAG + wykonanie wieloetapowe — `core/omni_planner.py:361`

`PlanStep(step_id, subsystem, action, parameters, depends_on)`, wykonanie
zależnościowe, raport z czasami na krok. **Ale**: cel rozpoznaje regexami
(`macro_phrases`, `is_composite_goal`), nie LLM-em. To planer sztywny —
działa dla „przygotuj mi system", nie dla celu, którego nie przewidzieli.

**Korekta (2026-12-11):** ten akapit twierdził, że nasz agent „ma pętlę
narzędziową, ale **jedną linię**", i nazywał to największą luką. To przestało
być prawdą i zostało w dokumencie przez kilka rund. `subagents.py` uruchamia
2-4 briefy **równocześnie** w ograniczonej puli wątków-daemonów,
`ultron_delegate` jest narzędziem rdzeniowym (model może po nie wyciągnąć sam),
a `planner.py` robi DAG z `depends_on` i wykonuje kroki równolegle. Różnica
względem Brahmy jest w drugą stronę: ich planer rozpoznaje cel regexami, nasz
jest planowany przez model i walidowany jako DAG przed wykonaniem.

Wniosek dla planu: **ta pozycja nie jest luką.** Planer i delegacja są zrobione
i przetestowane (`test_tasks_run_concurrently_not_in_sequence`).

### 2. Sensorium — percepcja kontekstu — `core/sensorium.py`

Ciągły daemon: który proces ma fokus, jak długo, czy user jest idle
(`GetLastInputInfo` na Windows), vitals. Ultron ma `watcher.py`, ale ten
obserwuje **system** (RAM, dysk, bateria), nie **użytkownika**.

### 3. Pamięć z TF-IDF/BM25 i wykrywaniem nawyków — `core/memory_cortex.py`

SQLite WAL, scoring leksykalny + semantyczny, zanik czasowy, waga ważności,
**habit graph** (korelacja godzina/trigger → akcja). **Korekta:** `patterns.py`
już to robi — `turn_signatures` ma kolumnę `hour`, `candidates()` grupuje po
sygnaturze i godzinie, a `distinct_days` odsiewa przypadkowe zbiegi. Twierdzenie
o „braku grafu korelacji" było nieprawdziwe, gdy powstało.

### 4. Weryfikacja wykonania — `core/execution_reflection.py`

Po każdej akcji sprawdza **czy stan faktycznie się zmienił** (RAM spadł,
proces wstał, port otwarty) i diagnozuje przyczynę porażki. Nasz agent ufa
wynikowi narzędzia. Uczciwie: to dobra idea i tania w implementacji.

### 5. Sterowanie sprzętem i mediami

`computer_settings.py` (głośność, jasność, power), `computer_control.py`
(mysz/klawiatura), `audio_devices.py`, `hotkey.py` (globalne skróty).
Mamy `system_control` w skills; jasność jest w `ultron brightness` / `hardware.py`, mysz i klawiatura w `input.control`. Brakuje hotkeyów globalnych.

### 6. Aplikacja mobilna — `brahma-connect-android/` + `brahma_connect/gateway/`

Prawdziwy Android (Gradle, `app/`), gateway z pairingiem, autoryzacją,
`capability_manager`, `command_router`, `discovery`, WebSocket. My mamy
`android_host.py` — mostek ADB, nie sparowane urządzenie.

### 6b. Bramka potwierdzeń nie do sfałszowania — `core/confirm.py`

U nich: akcja chroniona flagą, którą **model sam podaje** (`confirmed=yes`), więc
bramka jest sugestią, nie ograniczeniem. U nas był ten sam kształt: `ultron_heal`
brał `dry_run` z argumentów modelu, a `dry_run=false` ustawiało też
`verification=None` — model mógł **wyłączyć sprawdzenie własnej poprawki**.
✅ `src/ultron/consent.py`: decyzja należy do użytkownika, w kanale, którego
model nie pisze. Zgoda jest per *odcisk palca* (narzędzie + argumenty), więc
zgoda na jeden plik nie jest zgodą na każdy. Odmowa jest zapamiętana i nie
wygasa; brak interfejsu zostawia żądanie jako `PENDING`, nigdy `GRANTED`.

### 6c. `flowstate` — zapis stanu pracy (`core/flowstate.py`)

✅ `src/ultron/workspace.py`. U nich: czyta tytuły wszystkich okien i zgaduje,
co uruchomić. U nas: **nic nie jest przechwytywane automatycznie** — tytuł okna
jest treścią, a „zapisz stan pracy" nie może po cichu znaczyć „zapisz nazwy
wszystkich otwartych dokumentów". Wpisy (url/path/app/command) są deklaratywne,
czytelne w JSON-ie i odrzucane przy zapisie, jeśli nie da się ich spełnić.
Przywrócenie domyślnie **na sucho**; częściowe przywrócenie jest raportowane
jako częściowe.

### 6d. `reminder.py` — rutyny, które nie działają (`patterns.py`)

To nie zarzut do Brahmy, a do nas: `add_routine` **zapisywał** rutynę,
`due_routines` ją **wyliczał**, API ją **pokazywało** — i nikt jej nigdy nie
uruchamiał. ✅ `src/ultron/scheduler.py`: pętla w `ultron serve`, obecność
z sensorium (nieznana = nieobecny), brak powtórki po błędzie, limit przy
nadrabianiu zaległości.

### 7. Desktop UX, którego nie mamy

| Moduł | Co robi |
|---|---|
| `flowstate.py` | snapshot otwartych okien/kart/workspace'ów → przywrócenie |
| `confirm.py` | bramka potwierdzeń **nie do sfałszowania przez model** (token sesji) |
| `globe_window.py`, `radar_hud.py`, `circuit_hud.py` | wizualizacje 3D/2D |
| `live_voice_engine.py` | Gemini Live, full-duplex, barge-in |
| Dashboard web (`dashboard/server.py`) | panel zdalny + voice.html |

Nasze GUI to PyQt6 z jednym oknem. Ich UX jest wyraźnie bogatszy — ale to
również **najdroższa** pozycja do nadrobienia i najmniej krytyczna.

### 8. Integracje biurowe i media

`office_builder.py`, `pdf_tools.py`, `docx_tools.py`, `image_generator.py`,
`playwright_mcp_client.py`, `spotify_controller.py`, `youtube_video.py`,
`google_workspace_mcp.py`, `instagram_*`.

My mamy `documents.py` (docx/xlsx/pptx/pdf) — czyli **rdzeń już jest**.

**Korekta (2026-12-11):** generator obrazów też już jest — `images.py`,
narzędzie `ultron_draw` i komenda `ultron draw`. Nie przez ciężką zależność,
lecz przez klucz, który użytkownik już ma (OpenAI albo Gemini), albo przez
lokalny serwer wskazany w `ULTRON_IMAGE_BASE_URL`. Gdy nie ma żadnego z nich,
mówi to wprost i nazywa rozwiązanie. Brakuje więc tylko przepływu
YouTube/Spotify jako gotowych recipes — i to jest w Brahmie raczej wygodą niż
funkcją, bo obie mają MCP.

Jedna rzecz, której ten moduł świadomie **nie** robi: nie udaje. Ścieżka do
nieistniejącego pliku jest gorsza niż błąd, a obrazek z szumu — gorszy niż oba.

## Co Ultron ma, a Brahma nie — i musi tego pilnować

To nie jest lista przechwałek, tylko **rzeczy, których nie wolno oddać**
podczas nadrabiania.

| Mechanizm | Ultron | Brahma |
|---|---|---|
| Sandbox skilla | AST + zakaz imports + RLIMIT_CPU/AS + brak sieci (7 użyć RLIMIT) | `skill_crucible.py` — subprocess z timeoutem, komentarz „sandboxed", bez limitów jądra |
| Pętla narzędzi | 41 narzędzi + MCP, wyniki wstrzykiwane z powrotem | regex + kilka ścieżek LLM |
| Healer | patch całego pliku, weryfikacja testami, **automatyczny rollback** | `auto_heal_engine.py` — patch bez dowodu |
| Undo | wspólny stack, `push/peek/history/clear`, głębokość | `undo.py` (podobny) |
| Permisje | `granted` / `revoked` z timestampem, `PermissionDenied` | `confirm.py` — dobre, ale węższe |
| Testy | 322 w CI na 3 OS, timeout per test | 948 asercji, brak lintu w CI |

## Plan — kolejność, która ma sens

Zasada: **bierzemy mechanizm, nie moduł.** Kopiowanie 80k linii Brahmy dałoby
projekt, którego nie da się utrzymać — dokładnie to widać w 3 sierotach i
regexowym planerze.

### Faza 1 — fundament (daje najwięcej za najmniej)

1. ✅ **`src/ultron/planner.py`** — zrobione. DAG z `depends_on`, wykonanie
   równoległe, raport per krok, `$steps.<id>.result` do przekazywania wyników.
   Różnica względem Brahmy: planowanie **przez LLM** (narzędzie `ultron_plan`
   w agencie), DAG jako walidacja i struktura wykonania, nie regex. Zależność
   jest **wyprowadzana z przepływu danych** — model, który zapomni
   `depends_on`, nie dostanie kroków równolegle. Plan jest odrzucany w całości,
   zanim cokolwiek się wykona.
2. ✅ **`src/ultron/verify.py`** — zrobione. Narzędzie deklaruje warunek
   (`{"verify": {"path": ...}}`), agent sprawdza świat i dokleja werdykt do
   wyniku, który widzi model. Różnica względem Brahmy: sprawdzenie, którego
   **nie da się wykonać, mówi to wprost** („nie sprawdzono"), zamiast zaokrąglać
   do sukcesu. Bez tego „udało się" znaczy „nie rzuciło wyjątku".
3. ✅ **`src/ultron/sensorium.py`** — zrobione. Obecność użytkownika (idle
   przez `GetLastInputInfo` / `ioreg` / `loginctl`) podłączona tam, gdzie
   `watcher.py` **już czytał** `user_active` i `hour` — czyli reguła
   „późna sesja" po raz pierwszy może zadziałać. Gdy platforma nie umie
   odpowiedzieć, wynik to `None`, nie `True`. Świadomie **nie** czytamy tytułów
   okien ani klawiszy: wiedza „ktoś jest" wystarcza, żeby zdecydować, czy
   mówić; wiedza „co pisze" to inny produkt.

   **Uzupełnienie (2026-12-11):** do tej pory `presence()` czytał tylko
   watcher i scheduler. Sam agent — ten, który odpowiada w rozmowie — nigdy nie
   pytał, więc pytanie wpisane godzinę temu dostawało odpowiedź, jakby ktoś stał
   nad klawiaturą. Teraz `_llm_turn` dokleja do promptu zdanie „użytkownik jest
   nieobecny od ~N minut", a przy `None` — nic, bo nieznana obecność nie jest
   nieobecnością. Test: `test_the_agent_is_told_when_the_person_went_away`.

### Faza 2 — powierzchnia

4. ✅ `src/ultron/hardware.py` — głośność i jasność (pycaw / osascript /
   pactl-amixer / sysfs-xrandr), z undo i `capabilities()`, które mówi, czego ta
   maszyna **nie** umie. Skill: `sound_and_screen`.
5. ✅ **graf nawyków** w `patterns.py` — godzina liczona **na okręgu**
   (`circular_hour`), bo średnia 23:00 i 01:00 to południe. Próg ufności:
   ≥3 dni **i** rozrzut < 1 radian. Narzędzie `ultron_habits` + `/api/patterns`.
6. ✅ przepisy MCP: `image`, `youtube`, `weather`, `brave-search` — jako
   konfiguracja, nie kod. Wszystkie wyłączone domyślnie, sekrety puste.
   Mysz i hotkey globalny: ⬜ (świadomie poza zakresem — patrz niżej).
7. `flowstate` w wersji uczciwej: zapis i przywrócenie **naszych** okien, nie
   całego desktopu (to wymaga uprawnień, których nie chcemy).

### Faza 3 — UX i mobile (najdroższe, na końcu)

8. Dashboard web zamiast rozbudowy PyQt — mamy już `web/` i `api.py`.
9. Android: sparowany klient, nie ADB. To osobny projekt.

## Czego jeszcze nie wzięliśmy — i dlaczego

Uczciwa lista, nie lista pobożnych życzeń.

| Luka | Dlaczego nie teraz |
|---|---|
| `intent_dispatcher` (1051 l.) | Zero-opóźnieniowe rozpoznawanie komend przez cache regexów + similarity. My mamy `router.py` + `_classify`; ich przewaga jest w **latencji**, nie w zdolnościach. Mierzalne, ale nie zmienia tego, co Ultron umie. |
| `net_sentinel` (1199 l.) | Ping, traceroute, speedtest, skan routera. Mamy `net_scan` i `system.network_info`. Reszta to diagnostyka sieciowa, nie agent. |
| `space_cleaner` (925 l.) | Usuwanie śmieci z dysku. Wymaga bazy „bezpiecznych do usunięcia" ścieżek **per system**; ryzykowne bez realnych testów na każdym z trzech. |
| `study_guard`, `game_sentinel` | Pomodoro i tryb gry. Nasz `watcher.py` już to sygnalizuje; osobny 700-liniowy moduł to koszt bez nowej zdolności. |
| `live_voice_engine` (656 l.) | Full-duplex Gemini Live z barge-in. **To realna luka** i najbardziej kosztowna: wymaga dostawcy z Live API, nie da się zrobić „przy okazji". |
| `brahma-connect-android` | Prawdziwa aplikacja Android + gateway z parowaniem. Osobny projekt (Gradle, APK), nie moduł Pythona. |
| Dashboard web | Mamy `gui/` (PyQt6) i `web/` (PWA), a `api.py` serwuje `/dashboard` — panel zdalny **jest**. Brakuje w nim tylko sterowania głosem (Live API). |
| HUD-y 3D (`globe_window`, `radar_hud`) | Demo, nie narzędzie. |

## Czego nie robić

- **Nie portować 43 modułów `core/`.** Trzy są sierotami, planer jest
  regexowy, a `net_sentinel.py` ma 1199 linii na ping i traceroute.
- **Nie dodawać HUD-ów 3D.** `globe_window.py` (782 linie) i `radar_hud.py` to
  demo, nie narzędzie; nie zwiększają zdolności agenta.
- **Nie udawać sandboxa.** Nasz Crucible jest realny; obniżenie go do poziomu
  `subprocess + timeout` byłoby regresem, nie parytetem.

## Kryterium „dorównaliśmy"

Nie liczba linii. Trzy pytania, na które Ultron ma odpowiadać **tak**:

1. Czy agent rozłoży cel na kroki z zależnościami i wykona je, raportując
   każdy osobno?
2. Czy po każdej akcji wie, **czy stan faktycznie się zmienił**?
3. Czy nowy skill przechodzi przez ten sam sandbox, co dotychczas?

Brahma odpowiada „tak" tylko na pierwsze — i to dla celów, które przewidział
autor. To jest przewaga, którą mamy i którą łatwo stracić, goniąc funkcje.
