# Madrid Room Agent

> **Orquestación multi-agente con LangGraph, enrutamiento LLM por niveles de coste, visión multimodal efímera en RAM y automatización Human-in-the-Loop sobre Chrome CDP para la búsqueda inteligente de habitaciones en Madrid.**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph](https://img.shields.io/badge/LangGraph-StateGraph-1C3C3C?logo=langchain&logoColor=white)](https://www.langchain.com/langgraph)
[![Claude API](https://img.shields.io/badge/Anthropic-Claude%20Haiku%205.5%20%2B%20Sonnet%205.5-D97757?logo=anthropic&logoColor=white)](https://www.anthropic.com/)
[![MCP](https://img.shields.io/badge/MCP-Model%20Context%20Protocol-000000)](https://modelcontextprotocol.io/)
[![Playwright CDP](https://img.shields.io/badge/Playwright-Chrome%20CDP-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Control%20Center-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLite WAL](https://img.shields.io/badge/SQLite-WAL%20Mode-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/wal.html)

---

<p align="center">
  <img src="docs/assets/demo-walkthrough.gif" alt="Demostración interactiva de Madrid Room Agent" width="100%">
</p>

## Tabla de Contenidos

1. [Resumen Ejecutivo y Aspectos Arquitectónicos](#resumen-ejecutivo-y-aspectos-arquitectónicos)
2. [Demostración Visual y Resultados de Ejemplo](#demostración-visual-y-resultados-de-ejemplo)
3. [Máquina de Estados en LangGraph (`NightAgentState` y Topología)](#máquina-de-estados-en-langgraph-nightagentstate-y-topología)
4. [Enrutamiento LLM por Niveles de Coste y Embudo Multimodal](#enrutamiento-llm-por-niveles-de-coste-y-embudo-multimodal)
5. [Ingesta Multi-Fuente (MCP + Apify + IMAP + Playwright CDP) y Persistencia SQLite WAL](#ingesta-multi-fuente-mcp--apify--imap--playwright-cdp-y-persistencia-sqlite-wal)
6. [Seguridad Human-in-the-Loop, Respeto Anti-Bot y Cola 1-Click](#seguridad-human-in-the-loop-respeto-anti-bot-y-cola-1-click)
7. [Estructura del Repositorio, Inicio Rápido y Configuración](#estructura-del-repositorio-inicio-rápido-y-configuración)
8. [Aviso Legal y Uso Responsable](#aviso-legal-y-uso-responsable)

---

## Resumen Ejecutivo y Aspectos Arquitectónicos

**Madrid Room Agent** es un proyecto de ingeniería orientado a demostrar cómo diseñar un sistema agéntico autónomo de principio a fin bajo restricciones reales de coste de inferencia, latencia, consistencia transaccional y seguridad operacional.

En lugar de delegar todo el volumen de anuncios a un modelo grande con navegación indiscriminada, el sistema implementa una arquitectura de **embudo progresivo en cuatro etapas** gobernada por una máquina de estados explícita (`LangGraph`), acoplada a un centro de control web (`FastAPI` + `APScheduler`) y una capa de persistencia concurrente (`SQLite` en modo `WAL`).

### Pilares de Ingeniería

- **Orquestación con Estado y Puntos de Parada Seguros (`LangGraph`)**: La clase `NightRunManager` (`src/agent/graph.py`) ejecuta un `StateGraph` compilado sobre `NightAgentState`, con soporte para ejecución nocturna completa (`full_night`), modo solo evaluación (`scrape_and_eval_only`), reanudación de cola (`send_queued_only`) y cancelación cooperativa vía `stop_event`.
- **Enrutamiento LLM por Niveles de Coste (*Cost-Tiered Routing*)**: Separa el filtrado determinista sin tokens (`hard_filters.py`), el triaje rápido por lotes con `claude-haiku-5-5` (`BatchTriageOutput`), la inspección visual en Haiku Vision (`PhotoInspectionReport`) y la síntesis profunda + redacción con `claude-sonnet-5-5` (con cadena automática de *fallback* hacia `claude-opus-5-5` ante errores `404` o truncamientos de esquema JSON).
- **Visión Multimodal Efímera *Zero-Disk* en RAM**: Las fotografías de los candidatos se descargan asíncronamente en memoria con `httpx`, se validan por *magic bytes*, MIME real y límite estricto de 4 MB (`_MAX_IMAGE_BYTES`), y se codifican directamente a Base64 sin escribir ficheros temporales en disco.
- **Ingesta Multi-Fuente y Deduplicación Canónica**: `harvest_all_sources` (`src/connectors/aggregator.py`) unifica servidores MCP remotos/locales, Apify MCP/REST v2, alertas de correo IMAP y recolección por navegador Chrome CDP, consolidando registros mediante normalización de URL (`canonicalize_url`) y huella SHA-256 (`_compute_fingerprint`).
- **Seguridad Human-in-the-Loop y Cero Evasión Anti-Bot**: El navegador se conecta en modo visible (`headless=False`) preferentemente al Chrome habitual del usuario vía CDP (`127.0.0.1:9222`). Ante cualquier señal de verificación humana (`detect_human_verification`), el agente **aborta el envío automático de inmediato**, transiciona la ejecución a `paused_captcha` y deriva los mensajes pendientes a la **Cola 1-Click** del Dashboard.

---

## Demostración Visual y Resultados de Ejemplo

Las siguientes capturas de alta resolución provienen directamente del Centro de Control ejecutándose con el *seeder* sintético (`seed-demo` + `DEMO_MODE=1`, sin claves de API ni datos personales):

![Centro de Control Nocturno y Embudo de Conversión](docs/assets/01-control-center-overview.png)
*Vista principal del Dashboard: KPIs en tiempo real (`1.248` anuncios escaneados → `64` evaluados multimodalmente → `22` enviados + `6` en cola 1-Click), barra de embudo de 5 etapas y tarjetas con etiquetas visuales y subpuntuaciones.*

| Evaluación Multimodal y Desglose (`DeepEvaluation`) | Inspector Interactivo de LangGraph (`StateGraph`) |
| :---: | :---: |
| ![Evaluación Multimodal](docs/assets/02-multimodal-room-evaluation.png) | ![Inspector LangGraph](docs/assets/03-interactive-langgraph-inspector.png) |
| Galería fotográfica, 4 métricas desglosadas (*Calidad/Precio, Ubicación, Habitación, Convivencia*), pros/alertas y borrador de mensaje personalizado. | Topología SVG de `build_night_agent_graph()`, selector de rutas condicionales (`full_night`, `scrape_and_eval_only`, `send_queued_only`) e inspector de nodos/SQLite. |

| Búsqueda Puntual (*Ad-Hoc*) y Consola en Vivo |
| :---: |
| ![Búsqueda Aparte y Consola](docs/assets/04-adhoc-search-and-live-console.png) |
| Modal de consulta puntual (`POST /api/run/custom-search`) superpuesto a la bitácora en directo (`events_log`) sin sobrescribir `config/filters.yaml`. |

### Probar el Modo Demo en Local (sin API Key)

```powershell
uv run python -m src.main seed-demo
$env:DEMO_MODE = "1"; uv run python -m src.main dashboard
```

```bash
# En Linux / macOS:
uv run python -m src.main seed-demo
DEMO_MODE=1 uv run python -m src.main dashboard
```

---

## Máquina de Estados en LangGraph (`NightAgentState` y Topología)

El grafo compilado en `build_night_agent_graph()` (`src/agent/graph.py`) modela el ciclo completo de ejecución como un flujo dirigido con enrutamiento condicional de entrada y de salida tras la redacción de mensajes.

### Topología del Grafo

```mermaid
flowchart TD
    START([START]) --> ROUTE_ENTRY{"_route_entry(state)"}

    ROUTE_ENTRY -->|"mode == 'send_queued_only'"| DISPATCH["dispatch_messages"]
    ROUTE_ENTRY -->|"mode == 'full_night' | 'scrape_and_eval_only'"| HARVEST["harvest_market"]

    HARVEST --> HARD["hard_filter"]
    HARD --> TRIAGE["fast_triage"]
    TRIAGE --> ENRICH["enrich_details"]
    ENRICH --> DEEP["deep_multimodal_eval"]
    DEEP --> DRAFT["draft_messages"]

    DRAFT --> ROUTE_AFTER{"_route_after_draft(state)"}
    ROUTE_AFTER -->|"mode == 'scrape_and_eval_only' o stop_event"| PENDING["mark_pending_1click"]
    ROUTE_AFTER -->|"mode == 'full_night'"| DISPATCH

    PENDING --> FINALIZE["finalize_run"]
    DISPATCH --> FINALIZE
    FINALIZE --> END_NODE([END])
```

### Contrato de Estado (`NightAgentState`)

`NightAgentState` es un `TypedDict` compartido que transporta tanto los parámetros efectivos de la ejecución (incluyendo *overrides* efímeros de búsquedas puntuales) como los contadores acumulados del embudo y señales de interrupción:

- **Control y configuración efectiva**: `run_id`, `mode` (`"full_night"` | `"scrape_and_eval_only"` | `"send_queued_only"`), `dry_run`, `custom_search`, `effective_filters`, `effective_settings`.
- **Contadores del embudo**: `scraped_count`, `new_count`, `hard_passed_count`, `triage_passed_count`, `deep_evaluated_count`, `drafted_count`, `messages_sent`, `messages_pending`.
- **Resiliencia y estado de parada**: `captcha_paused`, `errors`.

### Especificación de Nodos y Efectos de Persistencia

| Nodo (`graph.py`) | Función Principal | Estado Leído / Actualizado | Persistencia en SQLite (`database.py`) |
| :--- | :--- | :--- | :--- |
| `harvest_market` | Resuelve `custom_search` (vía `parse_custom_search_request`), ejecuta `harvest_all_sources` e ingesta URLs manuales. | Lee `run_id`, `mode`, `custom_search`, `errors`, `captcha_paused`. Actualiza `effective_filters`, `effective_settings`, `scraped_count`, `new_count`, `captcha_paused`, `errors`. | `db.upsert_listing` (inserta nuevos o enriquece existentes), `db.update_run` (`current_phase="harvest"`, contadores), `db.log_event`. |
| `hard_filter` | Ejecuta el filtrado determinista sin LLM (`evaluate_hard_filters`) sobre anuncios pendientes. | Lee `run_id`, `effective_filters`. Actualiza `hard_passed_count`. | `db.get_unfiltered_listings`, `db.mark_hard_filter`, `db.update_run` (`current_phase="hard_filter"`), `db.log_event`. |
| `fast_triage` | Lanza triaje estructurado por lotes (`run_fast_triage_batch`) con Claude Haiku 5.5 (`_TRIAGE_BATCH_SIZE=10`, concurrencia `4`). | Lee `run_id`, `effective_filters`, `effective_settings`, `errors`. Actualiza `triage_passed_count`, `errors`. | `db.get_untriaged_listings`, `db.update_triage`, `db.update_run` (`current_phase="fast_triage"`), `db.log_event`. |
| `enrich_details` | Enriquece características y fotos vía Idealista MCP (`enrich_listings_via_idealista_mcp`) y navegador (`enrich_listings_details_via_browser`); re-evalúa `evaluate_hard_filters`. | Lee `run_id`, `effective_filters`, `effective_settings`, `captcha_paused`, `errors`. Actualiza `captcha_paused`, `errors`. | `db.get_candidates_for_deep_eval`, `db.update_listing_details`, `db.mark_hard_filter` + `db.update_user_flags(is_discarded=True)` si falla tras enriquecer, `db.update_run` (`current_phase="enrich_details"`). |
| `deep_multimodal_eval` | Ejecuta evaluación multimodal (`evaluate_room_multimodal`) con concurrencia `_DEEP_EVAL_CONCURRENCY=3`: Haiku Vision -> Sonnet 5.5. | Lee `run_id`, `effective_filters`, `effective_settings`, `errors`. Actualiza `deep_evaluated_count`, `errors`. | `db.get_candidates_for_deep_eval`, `db.update_evaluation`, `db.update_run` (`current_phase="deep_eval"`), `db.log_event`. |
| `draft_messages` | Redacta mensajes personalizados (`draft_personalized_message`, concurrencia `_DRAFT_CONCURRENCY=4`) y asigna cola automática (top <= 50) vs reserva 1-Click. | Lee `run_id`, `errors`. Actualiza `drafted_count`, `errors`. | `db.get_top_for_drafting`, `db.update_draft_message`, `db.update_message_status(..., "pending_1click")`, `db.update_run` (`current_phase="draft_messages"`). |
| `mark_pending_1click` | Convierte los mensajes en cola (`queued`) a estado manual `pending_1click` cuando el modo es `scrape_and_eval_only` o hubo `stop_event`. | Lee `run_id`. Actualiza `messages_pending`. | `db.get_queued_for_sending`, `db.update_message_status(..., "pending_1click")`, `db.update_run` (`messages_pending_1click`). |
| `dispatch_messages` | Ejecuta el envío escalonado en navegador (`dispatch_night_messages`) respetando pausas humanas, límite de 50 y detección CAPTCHA/login. | Lee `run_id`, `dry_run`, `captcha_paused`, `errors`. Actualiza `messages_sent`, `messages_pending`, `captcha_paused`, `errors`. | `db.get_queued_for_sending`, `db.update_message_status` (`sent`, `pending_1click`, `not_sendable`, `failed`), `db.update_run` (`current_phase="dispatch_messages"`). |
| `finalize_run` | Consolida el estado terminal (`completed`, `paused_captcha` o `stopped`) y cierra métricas del ciclo. | Lee todos los contadores acumulados, `captcha_paused`, `errors`. | `db.update_run` (`status`, `current_phase="done"`, `finished_at`, métricas finales), `db.log_event`. |

---

## Enrutamiento LLM por Niveles de Coste y Embudo Multimodal

Para evitar el envío masivo de texto e imágenes de alta resolución a modelos frontera, la arquitectura aplica un embudo progresivo donde cada fase reduce drásticamente el volumen de candidatos antes de escalar el coste computacional.

```mermaid
flowchart LR
    RAW["Anuncios Brutos (Multi-Fuente)"] --> S0["Stage 0 · Zero-Token: hard_filters.py + SHA-256"]
    S0 -->|"Pasan reglas duras"| S1["Stage 1 · Fast Triage: Haiku 5.5 · Lotes de 10 (BatchTriageOutput)"]
    S1 -->|"triage_passed = True"| S2["Stage 2 · DOM + RAM Vision: MCP + Browser + httpx (<=4MB) -> PhotoInspectionReport"]
    S2 -->|"Texto + Informe Visual"| S3["Stage 3 · Deep Synthesis: Sonnet 5.5 (+ Fallback Opus 5.5) -> DeepEvaluation + DraftedMessage"]
```

### Desglose de las 4 Etapas

#### Stage 0 — Filtrado Determinista Zero-Token y Deduplicación (`hard_filters.py` + `database.py`)
Antes de consumir un solo token de inferencia:
1. **Deduplicación canónica**: `canonicalize_url()` elimina parámetros de seguimiento, fragmentos y barras finales, mientras `_compute_fingerprint()` genera un hash **SHA-256** sobre `zona_normalizada | precio_eur | primeros_160_caracteres_descripcion` para detectar anuncios republicados o duplicados entre portales.
2. **Reglas deterministas (`evaluate_hard_filters`)**: Normaliza el texto con descomposición Unicode NFKD (`_normalize_text`) y aplica filtros estrictos de presupuesto (`min_monthly_eur`, `max_total_with_bills_eur`), zonas excluidas, palabras clave prohibidas (`hard_exclude_keywords`), prohibición explícita de visitas, disponibilidad futura incompatible (`_detect_future_availability`) y compatibilidad de género (respetando anuncios mixtos o indiferentes antes de descartar).

#### Stage 1 — Triaje Rápido por Lotes (`run_fast_triage_batch` en `evaluator.py`)
Los candidatos supervivientes pasan a **Claude Haiku 5.5** (`claude-haiku-5-5`) en un esquema de salida estructurada (`BatchTriageOutput` -> `list[SingleListingTriage]`):
- **Procesamiento concurrente controlado**: Los anuncios se compactan con `_summarize_listing_for_triage()` (truncando campos extensos) y se agrupan en lotes de **10 elementos** (`_TRIAGE_BATCH_SIZE = 10`) ejecutados en paralelo bajo `asyncio.Semaphore(4)` (`_TRIAGE_CONCURRENCY = 4`).
- **Estimación de costes reales**: Detecta si los suministros están incluidos o aparte; cuando no se especifican cifras concretas, suma una estimación realista para calcular `estimated_bills_eur` y `real_total_eur`, además de identificar honorarios de agencia (`has_agency_fee`) y compatibilidad de perfil.

#### Stage 2 — Enriquecimiento de DOM Completo + Visión *Zero-Disk* en RAM (`enrich_details_node` + `inspect_room_photos_haiku`)
Solo los candidatos aprobados en triaje (hasta `deep_evaluate_limit`) acceden a enriquecimiento completo:
1. **Enriquecimiento híbrido sin fricción**: Primero intenta completar ficha y características vía `enrich_listings_via_idealista_mcp` (llamando a `property_detail` sin abrir navegador). Para los candidatos que aún carecen de fotos o descripción suficiente, `enrich_listings_details_via_browser` (`src/sender/market_harvester.py`) abre la ficha en Chrome CDP, hace scroll y **pulsa automáticamente botones colapsados** (`"Ver más"`, `"Leer más"`, `"Leer descripción completa"`, `"Mostrar más"`), extrae la galería completa (DOM + expresiones regulares en HTML) y re-ejecuta `evaluate_hard_filters` sobre el texto ampliado para descartar falsos positivos tempranos.
2. **Visión Multimodal *Zero-Disk* en RAM (`_fetch_vision_image_blocks` + `inspect_room_photos_haiku`)**:
   - Descarga hasta `max_photos_per_listing` (máximo 20) en paralelo con `httpx.AsyncClient` (`asyncio.Semaphore(6)`, *timeout* de 8s).
   - Descarta archivos que superen `_MAX_IMAGE_BYTES` (**4 MB**), inspecciona cabeceras HTTP, **magic bytes** binarios y extensión (`_detect_image_mime` para JPEG, PNG, WebP y GIF) y codifica los bytes en Base64 **directamente en memoria RAM**, sin escribir ninguna imagen en el sistema de archivos.
   - **Claude Haiku 5.5 Vision** consolida todas las fotos en un `PhotoInspectionReport` objetivo (`room_spaciousness`, `bed_size`, `natural_light`, `renovation_condition`, `has_desk`, `has_living_room_visible`, `private_bathroom_visible`, `visual_tags`, `visual_red_flags`, `visual_summary`).

#### Stage 3 — Síntesis Multimodal Profunda y Redacción (`evaluate_room_multimodal` + `draft_personalized_message`)
El modelo principal **Claude Sonnet 5.5** (`claude-sonnet-5-5`) sintetiza la evaluación final sin necesidad de reenviar los binarios de las imágenes:
- **Contexto unificado**: Combina la ficha completa del anuncio, el `PhotoInspectionReport` estructurado de Haiku Vision, el perfil calibrado `config/taste_profile.yaml` (`load_taste_profile()`) y ejemplos *few-shot* reales extraídos de SQLite (`db.get_preference_examples()`, comparando favoritos y descartados recientes) para generar `DeepEvaluation` (`score`, `price_value_score`, `location_score`, `room_quality_score`, `vibe_score`, `estimated_total_eur`, `pros`, `cons`, `vision_tags`, `summary`, `recommended_action`).
- **Resiliencia y Fallback Chain (`_invoke_structured_with_fallback`)**: Gestiona incompatibilidades de temperatura en la familia Claude 5.x (`_supports_custom_temperature`), reintenta automáticamente con el doble de `max_tokens` si el JSON estructurado se trunca y recorre una cadena de respaldo configurada (`fallback_model: claude-opus-5-5`, `claude-sonnet-4-6`, `claude-haiku-4-5-20251001`, `claude-opus-5-5`) ante respuestas `404 not_found_error`.
- **Redacción acotada (`draft_personalized_message`)**: Redacta mensajes naturales (`DraftedMessage`, concurrencia `4`) recortados limpiamente bajo el límite del cuadro de chat (`_trim_to_max_chars(..., limit=545)`). Los mejores candidatos hasta `max_messages_per_night` (<= 50) quedan en cola automática (`queued`), mientras que el resto de borradores hasta `max_drafts_to_prepare` (p. ej. 150) se preparan directamente en estado `pending_1click`.

### Módulo de Búsqueda Puntual (*Ad-Hoc Custom Search*)

El endpoint `POST /api/run/custom-search` (`CustomSearchRequest` en `src/web/app.py`) permite lanzar exploraciones ad-hoc en lenguaje natural o por URLs directas sin contaminar la configuración permanente del usuario:
1. El frontend envía el prompt libre, zonas opcionales, tope de precio, requisitos extra o `custom_urls` al `NightRunManager`.
2. Dentro de `harvest_market_node`, `parse_custom_search_request()` invoca a `claude-haiku-5-5` para estructurar la petición en `CustomSearchOverrides` (`zones`, `max_total_with_bills_eur`, `extra_requirements`, `exclude_keywords`, `summary`).
3. Los filtros y ajustes resultantes se inyectan como copias efímeras en `effective_filters` y `effective_settings` dentro de `NightAgentState`, dejando **intactos** los archivos `config/filters.yaml` y `config/settings.yaml`.

---

## Ingesta Multi-Fuente (MCP + Apify + IMAP + Playwright CDP) y Persistencia SQLite WAL

### Orquestador de Conectores (`harvest_all_sources` en `src/connectors/aggregator.py`)

El agregador ejecuta cuatro fuentes complementarias en orden de menor a mayor fricción sobre los portales y consolida los resultados en memoria mediante `_deduplicate_listings()` y `_merge_listing()` (preservando siempre el título más descriptivo, la descripción más extensa y la unión deduplicada de fotos y atributos):

1. **Idealista Remote MCP + Servidores MCP Personalizados (`src/connectors/idealista_mcp.py`)**:
   - `fetch_via_claude_remote_mcp` conecta con el endpoint remoto de Idealista (`https://mcp-app.idealista.com/claude/v1/mcp`) usando el cliente MCP beta de Anthropic (`search_properties` y `property_detail`), con cero huella de navegador.
   - `fetch_via_custom_mcp_servers` utiliza `MultiServerMCPClient` (`langchain-mcp-adapters`) para integrar servidores MCP adicionales vía `stdio`, `streamable_http`, `sse` o `websocket`.
2. **Apify MCP / REST v2 (`src/connectors/apify_connector.py`)**:
   - Si `APIFY_API_TOKEN` está definido, `fetch_via_apify` consulta el servidor MCP oficial de Apify (`https://mcp.apify.com`) o sus endpoints REST v2 para capturar anuncios multi-portal dentro del margen presupuestario.
3. **Alertas de Correo IMAP (`src/connectors/email_alerts.py`)**:
   - `fetch_via_email_alerts` lee alertas recientes vía `imaplib` y `BeautifulSoup` para extraer enlaces canónicos y precios de Idealista, Badi, Fotocasa y Pisos.com.
4. **Playwright CDP Browser Harvester (`src/sender/market_harvester.py`)**:
   - `harvest_madrid_via_browser` recorre los distritos mapeados en `IDEALISTA_DISTRICT_SLUGS` ordenados por fecha de publicación más reciente y realiza un barrido complementario en Badi (`_harvest_badi_pages`), con pausas aleatorias interrumpibles (`2.5s–5.0s`) entre páginas.

### Persistencia Concurrente en SQLite WAL (`src/core/database.py`)

La clase `Database` (singleton protegido por `threading.RLock()`) configura SQLite para soportar lecturas simultáneas desde el Dashboard FastAPI y escrituras asíncronas desde LangGraph sin bloqueos:

- **Pragmas de concurrencia**: `PRAGMA journal_mode=WAL;`, `PRAGMA synchronous=NORMAL;`, `PRAGMA busy_timeout=5000;`.
- **Esquema indexado**:
  - `listings`: Almacena datos normalizados, huella SHA-256 (`fingerprint`), veredictos de cada etapa (`hard_filter_*`, `triage_*`, `deep_*`), borradores, flags de usuario (`is_favorite`, `is_discarded`, `got_reply`) y ciclo de vida del mensaje (`message_status`).
  - `night_runs`: Historial de ejecuciones (`run_id`, `status`, `current_phase`, métricas agregadas, `captcha_paused`, `last_error`).
  - `events_log`: Bitácora estructurada en tiempo real consumida por el visor de eventos del Dashboard (`/api/events`).
- **Gestión del estado `not_sendable` y anuncios dados de baja**: Durante el enriquecimiento (`market_harvester.py`) y el despacho (`message_dispatcher.py`), el sistema detecta anuncios expirados o retirados (`DEACTIVATED_MARKERS`: *"este anuncio ya no está publicado"*, *"anuncio dado de baja"*, *"este inmueble ya no está disponible"*, *"no encontramos lo que buscas"*), así como anuncios sin formulario web de contacto (p. ej., solo teléfono o Reserva Online). Estos registros se marcan automáticamente como `message_status = 'not_sendable'` para evitar reintentos estériles y mantener limpia la cola operativa.

---

## Seguridad Human-in-the-Loop, Respeto Anti-Bot y Cola 1-Click

El subsistema de navegador (`src/sender/browser_session.py` y `src/sender/message_dispatcher.py`) está diseñado bajo un principio estricto de **no confrontación y control humano**:

- **Sesión Real sobre Chrome CDP (`persistent_browser_session`)**:
  - Protegido por un cerrojo asíncrono global (`BROWSER_LOCK`) y ejecutado siempre con interfaz gráfica visible (`headless=False`).
  - Cuando `browser.use_normal_chrome_cdp` está activo, `launch_normal_chrome_for_cdp` inicia o se acopla al Google Chrome estándar del sistema por **DevTools Protocol** (`http://127.0.0.1:9222`, perfil `data/chrome_normal_profile`), evitando las banderas de automatización de Playwright para permitir inicios de sesión normales (incluyendo *Google Sign-In*) y desconectándose limpiamente sin cerrar la ventana del usuario. Como respaldo, utiliza un perfil persistente en `data/browser_profile`.
- **Detección Pasiva de Verificación Humana (`detect_human_verification`)**:
  - Inspecciona URL, título de página, `iframes` y contenedores visibles del DOM en busca de marcadores conocidos (`captcha-delivery.com`, `datadome`, `g-recaptcha`, `cf-turnstile`, *"verifica que eres humano"*, *"acceso bloqueado"*, *"unusual traffic"*, *"demasiadas peticiones"*).
  - **Prohibición absoluta de evasión**: El agente **nunca** intenta resolver, pulsar, burlar ni automatizar CAPTCHAs o retos anti-bot.
- **Pausa Inmediata (`paused_captcha`) y Fallback a Cola 1-Click**:
  - Si `detect_human_verification` (o `_is_login_required`) detecta cualquier reto antes de abrir el formulario, tras abrirlo o después de enviarlo, `dispatch_night_messages` detiene inmediatamente el bucle, marca todos los candidatos restantes como `pending_1click` y `finalize_run` registra `status = "paused_captcha"`.
  - El Dashboard muestra una alerta destacada y permite al usuario revisar cada borrador, editarlo si lo desea, abrir el anuncio y enviarlo manualmente marcándolo con **1 clic** (`PATCH /api/listings/{listing_id}`).
- **Ritmo Humano y Límites Duros (`message_dispatcher.py`)**:
  - Tope absoluto en código de `HARD_MAX_MESSAGES_PER_NIGHT = 50`.
  - Retraso aleatorio (*jitter*) entre envíos (`min_delay_seconds=95` a `max_delay_seconds=210`).
  - Descansos prolongados por lote (`batch_rest_seconds=420` cada `batch_size_before_rest=10` mensajes enviados).
  - Soporte nativo para `dry_run=True` y parada inmediata mediante `interruptible_sleep` ante `stop_event`.

---

## Estructura del Repositorio, Inicio Rápido y Configuración

### Estructura del Proyecto

```text
madrid-room-agent-portfolio/
├── .env.example                       # Plantilla de credenciales y puerto del Dashboard
├── .gitignore
├── LICENSE                            # Licencia MIT
├── pyproject.toml                     # Dependencias y metadatos (Python >= 3.12, uv)
├── README.md
├── docs/
│   └── assets/                        # Capturas Retina y GIF animado de demostración
├── config/
│   ├── settings.yaml                  # Modelos Claude, conectores MCP/Apify, pacing y Chrome CDP
│   ├── filters.example.yaml           # Plantilla de filtros (presupuesto, zonas, palabras clave)
│   ├── filters.yaml                   # Filtros activos del usuario (ignorados/personalizados)
│   ├── profile.example.yaml           # Plantilla de perfil del inquilino para mensajería
│   ├── profile.yaml                   # Perfil activo del inquilino
│   ├── taste_profile.example.yaml     # Plantilla de preferencias calibradas y trade-offs
│   └── taste_profile.yaml             # Perfil de gusto calibrado desde favoritos
├── scripts/
│   ├── login_session.py               # Asistente CLI de login persistente
│   ├── open_chrome_login.ps1          # Lanzador PowerShell de Chrome CDP para login
│   ├── run_tonight.ps1                # Lanzador PowerShell del ciclo nocturno
│   ├── seed_demo_data.py              # Script standalone para poblar SQLite en modo demo
│   └── start_dashboard.ps1            # Lanzador PowerShell del Dashboard FastAPI
└── src/
    ├── main.py                        # Entrypoint CLI (dashboard, run-night, login, seed-demo)
    ├── agent/
    │   ├── evaluator.py               # Triaje Haiku, Visión RAM, Deep Eval Sonnet y Custom Search
    │   ├── graph.py                   # LangGraph StateGraph, NightAgentState y NightRunManager
    │   └── hard_filters.py            # Filtrado determinista zero-token
    ├── connectors/
    │   ├── __init__.py                # Canonicalización de URLs, IDs y parsers compartidos
    │   ├── aggregator.py              # Orquestador harvest_all_sources y deduplicación
    │   ├── apify_connector.py         # Conector Apify MCP y REST API v2
    │   ├── email_alerts.py            # Parser IMAP para alertas de portales
    │   └── idealista_mcp.py           # Conector Idealista Remote MCP y Custom MCP Servers
    ├── core/
    │   ├── config.py                  # Carga de .env y secciones YAML
    │   ├── database.py                # Repositorio SQLite WAL (listings, night_runs, events_log)
    │   ├── demo_seed.py               # Generador determinista de datos demo sin PII
    │   └── models.py                  # Modelos Pydantic v2 (RoomListing, TriageResult, DeepEvaluation, DraftedMessage)
    ├── sender/
    │   ├── browser_session.py         # Sesión Chrome CDP / Playwright y detect_human_verification
    │   ├── market_harvester.py        # Escaneo de distritos y enriquecimiento de DOM/fotos
    │   └── message_dispatcher.py      # Despacho nocturno escalonado y fallback 1-Click
    └── web/
        ├── app.py                     # API FastAPI + APScheduler (incluye DEMO_MODE)
        └── static/                    # Interfaz web del Centro de Control (HTML/CSS/JS + demo/*.webp)
```

### Inicio Rápido (*Quickstart*)

1. **Instalar dependencias con `uv`** (Python 3.12+ requerido):

   ```bash
   uv sync
   uv run playwright install chromium
   ```

2. **Configurar variables de entorno**:

   ```bash
   cp .env.example .env
   ```

   Edita `.env` (o configúralo directamente desde el Dashboard vía `PUT /api/config/apikey`):
   - `ANTHROPIC_API_KEY`: Obligatoria para triaje, visión multimodal, evaluación profunda y redacción.
   - `APIFY_API_TOKEN`: Opcional; habilita `https://mcp.apify.com` / REST v2.
   - `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_FOLDER`: Opcionales para ingesta de alertas de correo.
   - `DASHBOARD_HOST` (`127.0.0.1`) y `DASHBOARD_PORT` (`8000`).

3. **Preparar archivos de configuración en `config/`**:
   - **`config/settings.yaml`**: Define los modelos (`triage_model`, `vision_model`, `deep_model`, `fallback_model`), banderas de conectores (`enable_claude_remote_mcp`, `enable_apify_mcp`, `enable_browser_harvester`, `enable_email_alerts`), límites del embudo (`max_pages_per_zone`, `deep_evaluate_limit`, `max_photos_per_listing`), reglas de mensajería (`max_messages_per_night`, `max_drafts_to_prepare`, `min_score_to_send`, `min_delay_seconds`, `max_delay_seconds`, `batch_size_before_rest`, `batch_rest_seconds`), programación cron (`schedule`) y parámetros de Chrome CDP (`browser`).
   - **`config/filters.example.yaml` / `config/filters.yaml`**: Ciudad objetivo, rangos de presupuesto (`min_monthly_eur`, `max_monthly_eur`, `max_total_with_bills_eur`, `reject_agency_fee`), listas de zonas (`preferred`, `acceptable`, `excluded`), `hard_exclude_keywords`, requisitos de habitación/convivencia y reglas de disponibilidad (`move_in.require_immediate_availability`).
   - **`config/profile.example.yaml` / `config/profile.yaml`**: Datos del perfil de búsqueda utilizados tanto en el ajuste de compatibilidad como en la redacción de mensajes (`age`, `gender`, `occupation`, `work_modality`, `intended_stay`, `lifestyle`, `contact_phone`, `email`, `custom_instructions_for_message`).
   - **`config/taste_profile.example.yaml` / `config/taste_profile.yaml`**: Preferencias estéticas y funcionales calibradas (incluyendo `accepted_tradeoffs`) que orientan tanto el triaje rápido como la puntuación multimodal.

### Comandos CLI y Centro de Control Web

```bash
# 1. Iniciar el Dashboard Web local (FastAPI + APScheduler en http://127.0.0.1:8000)
uv run python -m src.main dashboard
# O en Windows PowerShell:
.\scripts\start_dashboard.ps1

# 2. Abrir Chrome normal (CDP 9222) / perfil persistente para iniciar sesión en portales
uv run python -m src.main login
# O en Windows PowerShell:
.\scripts\open_chrome_login.ps1

# 3. Ejecutar el grafo LangGraph directamente desde CLI
uv run python -m src.main run-night --mode full_night
uv run python -m src.main run-night --mode scrape_and_eval_only
uv run python -m src.main run-night --mode send_queued_only
uv run python -m src.main run-night --mode full_night --dry-run
```

#### Endpoints Principales de la API FastAPI (`src/web/app.py`)

| Método y Ruta | Descripción |
| :--- | :--- |
| `GET /` | Sirve la interfaz web del Centro de Control Nocturno y Matutino. |
| `GET /api/status` | Devuelve KPIs de SQLite, estado de ejecución, disponibilidad de API keys, sesión de navegador y cron. |
| `GET /api/listings` | Lista anuncios filtrados por `min_score`, `status`, `zone`, `portal`, `only_favorites` e `include_discarded`. |
| `PATCH /api/listings/{listing_id}` | Actualiza flags del usuario (`is_favorite`, `is_discarded`, `got_reply`), `draft_message` o estado 1-Click (`message_status`). |
| `GET /api/config` · `PUT /api/config/{section}` · `PUT /api/config/apikey` | Consulta y actualiza `settings.yaml`, `filters.yaml`, `profile.yaml` (re-sincronizando APScheduler) y secretos en `.env`. |
| `POST /api/run/start` | Lanza una ejecución LangGraph en segundo plano (`full_night`, `scrape_and_eval_only` o `send_queued_only`). |
| `POST /api/run/custom-search` | Ejecuta una búsqueda puntual con *overrides* efímeros (`CustomSearchRequest`) sin modificar `filters.yaml`. |
| `POST /api/run/stop` | Solicita parada cooperativa (`stop_event`) en el siguiente punto de control del grafo. |
| `POST /api/browser/login` | Abre el navegador Chrome CDP / persistente para autenticación manual en portales. |
| `GET /api/events` | Devuelve los últimos eventos operativos registrados en `events_log`. |

---

## Aviso Legal y Uso Responsable

> [!IMPORTANT]
> **Proyecto exclusivamente educativo, de investigación y demostración técnica de portafolio.**
>
> Este repositorio se publica con fines estrictamente didácticos para mostrar patrones de arquitectura en **LangGraph**, **enrutamiento LLM multimodal**, **Model Context Protocol (MCP)** y **automatización responsable**.

- **Responsabilidad del usuario**: Quien ejecute o adapte este código es el único responsable de cumplir con los Términos de Servicio (*Terms of Service*) de cualquier plataforma de terceros, la legislación vigente en materia de protección de datos y privacidad, y las políticas de límites de tasa (*rate limiting*).
- **Uso no soportado**: Queda explícitamente fuera de propósito y **no está soportado** el envío masivo de spam, la extracción abusiva sin consentimiento ni cualquier intento de eludir, resolver o evadir mecanismos CAPTCHA o sistemas de protección anti-bot (el propio software detiene su ejecución ante su detección).
- **Sin afiliación**: Este es un proyecto independiente sin afiliación, patrocinio ni relación oficial con **Idealista**, **Badi**, **Fotocasa**, **Pisos.com**, **Apify** ni **Anthropic**.
