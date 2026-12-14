"""Sanitized demo dataset seeder for the Madrid Room Agent portfolio showcase."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from src.core.database import _compute_fingerprint, get_db
from src.core.models import DeepEvaluation, RoomListing, TriageResult

DEMO_PHOTOS = {
    "chamberi": "/static/demo/room-chamberi.webp",
    "retiro": "/static/demo/room-retiro.webp",
    "centro": "/static/demo/room-centro.webp",
    "salamanca": "/static/demo/room-salamanca.webp",
    "arganzuela": "/static/demo/room-arganzuela.webp",
    "common": "/static/demo/flat-common-area.webp",
}


def _build_showcase_specs() -> list[dict[str, Any]]:
    """Return 12 rich, fictional showcase listings across Madrid districts."""
    return [
        {
            "id": "idealista:90000101",
            "portal": "idealista",
            "external_id": "90000101",
            "url": "https://www.idealista.com/inmueble/90000101/",
            "title": "Habitación luminosa con balcón y escritorio en Chamberí",
            "price_eur": 575,
            "zone": "Chamberí",
            "address": "Distrito Chamberí, Madrid",
            "size_m2": 15.5,
            "num_rooms": 3,
            "floor": "4ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación amplia y muy luminosa en piso reformado compartido con dos jóvenes "
                "profesionales (arquitecta e ingeniero). Cuenta con cama doble, escritorio ergonómico, "
                "armario empotrado de gran capacidad y balcón exterior a calle tranquila. "
                "Salón amplio, cocina equipada con lavavajillas y fibra simétrica de 1 Gbps. "
                "Buscamos persona tranquila, limpia y con contrato estable para estancia mínima de 6 meses."
            ),
            "photo_urls": [DEMO_PHOTOS["chamberi"], DEMO_PHOTOS["common"], DEMO_PHOTOS["retiro"]],
            "advertiser_name": "Piso Compartido Chamberí",
            "advertiser_type": "particular",
            "raw_attributes": [
                "15,5 m²",
                "Cama doble",
                "Balcón exterior",
                "Escritorio",
                "Fibra 1 Gbps",
                "Sin comisión de agencia",
            ],
            "published_text": "Hace 2 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=93,
                estimated_bills_eur=40,
                real_total_eur=615,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=94,
                price_value_score=93,
                location_score=96,
                room_quality_score=95,
                vibe_score=92,
                estimated_total_eur=615,
                pros=[
                    "Balcón exterior con abundante luz natural y orientación tranquila",
                    "Escritorio amplio ideal para teletrabajo híbrido + fibra 1 Gbps",
                    "Sin comisión de agencia y convivencia con perfiles afines",
                    "Piso reformado de solo 3 habitaciones con salón espacioso",
                ],
                cons=[
                    "Gastos de suministros (~40 €/mes) no incluidos en la renta base",
                ],
                vision_tags=[
                    "luz_natural",
                    "escritorio_amplio",
                    "balcon_exterior",
                    "piso_reformado",
                    "cama_doble",
                ],
                summary=(
                    "Candidato sobresaliente en Chamberí: combina luz natural directa, puesto de trabajo "
                    "completo para modalidad híbrida y convivencia tranquila de 3 personas dentro del presupuesto."
                ),
                recommended_action="send",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software en modalidad híbrida con contrato indefinido. "
                "Me ha encantado vuestra habitación en Chamberí, sobre todo la luz natural y el escritorio "
                "para trabajar. Busco un piso tranquilo y ordenado para 6-12 meses. "
                "¿Sigue disponible para visitarla esta semana? Mi WhatsApp es +34 600 000 000. ¡Gracias!"
            ),
            "message_status": "sent",
            "is_favorite": True,
            "got_reply": True,
        },
        {
            "id": "badi:badi-demo-02",
            "portal": "badi",
            "external_id": "badi-demo-02",
            "url": "https://badi.com/es/s/madrid/habitacion-demo-02",
            "title": "Suite tranquila con baño privado junto al Retiro",
            "price_eur": 590,
            "zone": "Retiro",
            "address": "Distrito Retiro, Madrid",
            "size_m2": 14.0,
            "num_rooms": 3,
            "floor": "3ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación exterior recién pintada a pocos minutos del parque del Retiro. "
                "Dispone de baño en suite, cama de 135 cm, mesa de estudio y ventanal climalit. "
                "Ambiente relajado, de lunes a viernes trabajamos en oficina o en remoto de forma silenciosa. "
                "Gastos de agua, luz y calefacción central repartidos (~40 €/mes). Trato directo con propietarios."
            ),
            "photo_urls": [DEMO_PHOTOS["retiro"], DEMO_PHOTOS["common"], DEMO_PHOTOS["salamanca"]],
            "advertiser_name": "Anfitrión Badi",
            "advertiser_type": "particular",
            "raw_attributes": [
                "14 m²",
                "Baño privado",
                "Ventanal climalit",
                "Cama 135 cm",
                "Sin agencia",
            ],
            "published_text": "Hace 3 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=91,
                estimated_bills_eur=40,
                real_total_eur=630,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=92,
                price_value_score=90,
                location_score=94,
                room_quality_score=93,
                vibe_score=91,
                estimated_total_eur=630,
                pros=[
                    "Baño privado en suite dentro del presupuesto objetivo",
                    "Aislamiento acústico climalit y entorno residencial junto al Retiro",
                    "Trato directo con la propiedad sin honorarios de intermediación",
                ],
                cons=[
                    "Ventana a patio de manzana amplio en lugar de calle principal",
                ],
                vision_tags=[
                    "bano_privado",
                    "aislamiento_climalit",
                    "mobiliario_moderno",
                    "zona_verde_cercana",
                ],
                summary=(
                    "Excelente equilibrio calidad-precio en Retiro gracias al baño privado y a la "
                    "buena conservación del piso. Ideal para quien prioriza silencio y cercanía a zonas verdes."
                ),
                recommended_action="send",
            ),
            "draft_message": (
                "¡Hola! Soy Alex, tengo 26 años y trabajo como Ingeniero/a de Software (modelo híbrido, "
                "contrato indefinido). Busco habitación tranquila en Retiro para 6-12 meses y la vuestra "
                "con baño privado y escritorio encaja genial. Soy muy limpio/a y respetuoso/a. "
                "¿Podríamos coordinar una visita? Tel/WhatsApp: +34 600 000 000."
            ),
            "message_status": "pending_1click",
            "is_favorite": True,
            "got_reply": False,
        },
        {
            "id": "idealista:90000103",
            "portal": "idealista",
            "external_id": "90000103",
            "url": "https://www.idealista.com/inmueble/90000103/",
            "title": "Habitación amplia en piso señorial tranquilo en Centro",
            "price_eur": 560,
            "zone": "Centro",
            "address": "Distrito Centro, Madrid",
            "size_m2": 16.0,
            "num_rooms": 4,
            "floor": "5ª planta exterior",
            "exterior": True,
            "description": (
                "Dormitorio de techos altos y suelo de madera en quinta planta con ascensor. "
                "Ventana grande con doble acristalamiento, cama doble, escritorio y estanterías. "
                "Piso de 4 habitaciones con dos baños completos y cocina office muy amplia. "
                "Compañeros entre 25 y 30 años, trabajadores en tecnología y consultoría, ambiente muy tranquilo."
            ),
            "photo_urls": [DEMO_PHOTOS["centro"], DEMO_PHOTOS["common"], DEMO_PHOTOS["chamberi"]],
            "advertiser_name": "Propietario Particular",
            "advertiser_type": "particular",
            "raw_attributes": [
                "16 m²",
                "Techos altos",
                "Ascensor",
                "Doble acristalamiento",
                "2 baños",
            ],
            "published_text": "Hace 4 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=89,
                estimated_bills_eur=45,
                real_total_eur=605,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=89,
                price_value_score=88,
                location_score=95,
                room_quality_score=87,
                vibe_score=88,
                estimated_total_eur=605,
                pros=[
                    "Ubicación céntrica excelente con conexión directa a líneas de metro y Cercanías",
                    "16 m² reales con techos altos y doble ventana aislante",
                    "Compañeros de perfil profesional similar (25-30 años)",
                ],
                cons=[
                    "Se comparten 2 baños entre 4 personas",
                    "Gastos estimados en torno a 45 €/mes en meses de invierno",
                ],
                vision_tags=[
                    "techos_altos",
                    "suelo_madera",
                    "doble_ventana",
                    "ubicacion_top",
                ],
                summary=(
                    "Habitación muy amplia y bien insonorizada en pleno Centro. La altura de quinta planta "
                    "asegura buena entrada de luz sin ruido de calle."
                ),
                recommended_action="send",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software en trabajo híbrido con contrato indefinido. "
                "Vi vuestro piso en Centro y me encaja muchísimo por amplitud, doble acristalamiento y "
                "ambiente tranquilo. Busco estancia de 6-12 meses. ¿Tendríais hueco para visitarlo "
                "estos días? Podéis escribirme al +34 600 000 000. ¡Un saludo!"
            ),
            "message_status": "sent",
            "is_favorite": True,
            "got_reply": True,
        },
        {
            "id": "idealista:90000104",
            "portal": "idealista",
            "external_id": "90000104",
            "url": "https://www.idealista.com/inmueble/90000104/",
            "title": "Habitación exterior reformada con gastos incluidos en Salamanca",
            "price_eur": 635,
            "zone": "Salamanca",
            "address": "Distrito Salamanca, Madrid",
            "size_m2": 13.5,
            "num_rooms": 3,
            "floor": "2ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación reformada a estrenar en distrito Salamanca con todos los gastos incluidos "
                "(luz, agua, calefacción central, internet 600 Mb y limpieza quincenal de zonas comunes). "
                "Cama doble con canapé abatible, escritorio junto a la ventana y aire acondicionado. "
                "Fianza de 1 mes y contrato flexible a partir de 4 meses."
            ),
            "photo_urls": [DEMO_PHOTOS["salamanca"], DEMO_PHOTOS["common"], DEMO_PHOTOS["retiro"]],
            "advertiser_name": "Vivienda Salamanca",
            "advertiser_type": "particular",
            "raw_attributes": [
                "13,5 m²",
                "Gastos incluidos",
                "Limpieza quincenal",
                "Aire acondicionado",
                "Canapé abatible",
            ],
            "published_text": "Hace 5 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=87,
                estimated_bills_eur=15,
                real_total_eur=650,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=87,
                price_value_score=84,
                location_score=91,
                room_quality_score=90,
                vibe_score=85,
                estimated_total_eur=650,
                pros=[
                    "Suministros y limpieza quincenal incluidos, coste mensual totalmente predecible",
                    "Aire acondicionado y mobiliario moderno en buen estado",
                    "Fianza legal de 1 mes y estancia flexible desde 4 meses",
                ],
                cons=[
                    "En el límite superior del presupuesto objetivo (635-650 €/mes)",
                ],
                vision_tags=[
                    "todo_incluido",
                    "aire_acondicionado",
                    "reforma_reciente",
                    "canape_almacenaje",
                ],
                summary=(
                    "Opción muy cómoda en Salamanca al incluir suministros y limpieza en el precio. "
                    "Aunque roza el techo presupuestario, ofrece gran calidad de acabados y cero sorpresas en facturas."
                ),
                recommended_action="send",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software con contrato indefinido y trabajo híbrido. "
                "Me interesa mucho la habitación en Salamanca; valoro especialmente la limpieza incluida "
                "y la flexibilidad de estancia (busco 6-12 meses). "
                "¿Cuándo podría pasar a verla? Mi contacto es +34 600 000 000. ¡Muchas gracias!"
            ),
            "message_status": "pending_1click",
            "is_favorite": True,
            "got_reply": False,
        },
        {
            "id": "badi:badi-demo-05",
            "portal": "badi",
            "external_id": "badi-demo-05",
            "url": "https://badi.com/es/s/madrid/habitacion-demo-05",
            "title": "Habitación con terraza compartida y salón en Arganzuela",
            "price_eur": 520,
            "zone": "Arganzuela",
            "address": "Distrito Arganzuela, Madrid",
            "size_m2": 14.5,
            "num_rooms": 3,
            "floor": "6ª planta exterior",
            "exterior": True,
            "description": (
                "Piso muy soleado en sexta planta con ascensor, salón con terraza y cocina recién equipada. "
                "La habitación tiene cama doble, escritorio amplio, silla ergonómica y mucha luz de mañana. "
                "Somos dos compañeros tranquilos que valoramos mantener las zonas comunes recogidas. "
                "Muy cerca de Madrid Río y varias paradas de metro/Cercanías."
            ),
            "photo_urls": [DEMO_PHOTOS["arganzuela"], DEMO_PHOTOS["common"], DEMO_PHOTOS["centro"]],
            "advertiser_name": "Comunidad Piso Arganzuela",
            "advertiser_type": "particular",
            "raw_attributes": [
                "14,5 m²",
                "6ª planta",
                "Terraza en salón",
                "Silla ergonómica",
                "Cerca Madrid Río",
            ],
            "published_text": "Hace 6 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=86,
                estimated_bills_eur=45,
                real_total_eur=565,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=85,
                price_value_score=91,
                location_score=83,
                room_quality_score=84,
                vibe_score=86,
                estimated_total_eur=565,
                pros=[
                    "Relación calidad-precio excelente (565 € totales estimados en 6ª planta luminosa)",
                    "Salón amplio con salida a terraza y equipamiento completo para teletrabajo",
                    "Convivencia reducida de solo 3 personas",
                ],
                cons=[
                    "Algo más alejado de Nuevos Ministerios (~25 min en Cercanías/Metro)",
                ],
                vision_tags=[
                    "mucha_luz",
                    "terraza_comun",
                    "buen_precio",
                    "ergonomia_teletrabajo",
                ],
                summary=(
                    "Alternativa muy sólida en Arganzuela con gran ahorro mensual frente a zonas prime "
                    "sin renunciar a luminosidad, salón amplio y ambiente tranquilo."
                ),
                recommended_action="send",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software en modelo híbrido con contrato indefinido. "
                "Vuestro piso en Arganzuela tiene una pinta estupenda, sobre todo la luz de la sexta planta "
                "y la terraza en el salón. Busco estancia tranquila de 6-12 meses. "
                "¿Estaría disponible para visita esta semana? WhatsApp: +34 600 000 000."
            ),
            "message_status": "sent",
            "is_favorite": True,
            "got_reply": True,
        },
        {
            "id": "badi:badi-demo-06",
            "portal": "badi",
            "external_id": "badi-demo-06",
            "url": "https://badi.com/es/s/madrid/habitacion-demo-06",
            "title": "Habitación exterior minimalista cerca de Metro Canal en Chamberí",
            "price_eur": 610,
            "zone": "Chamberí",
            "address": "Distrito Chamberí, Madrid",
            "size_m2": 13.0,
            "num_rooms": 3,
            "floor": "3ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación de diseño minimalista en piso compartido de 3 dormitorios y 2 baños. "
                "Incluye cama doble, escritorio, armario doble y buena entrada de luz natural. "
                "Edificio tranquilo con portero físico. Buscamos perfil profesional para entrar el próximo mes."
            ),
            "photo_urls": [DEMO_PHOTOS["chamberi"], DEMO_PHOTOS["common"], DEMO_PHOTOS["salamanca"]],
            "advertiser_name": "Anfitrión Badi",
            "advertiser_type": "particular",
            "raw_attributes": [
                "13 m²",
                "2 baños",
                "Portero físico",
                "Estilo minimalista",
                "Entrada próximo mes",
            ],
            "published_text": "Hace 7 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=84,
                estimated_bills_eur=35,
                real_total_eur=645,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=83,
                price_value_score=80,
                location_score=92,
                room_quality_score=84,
                vibe_score=81,
                estimated_total_eur=645,
                pros=[
                    "Zona muy bien comunicada con Nuevos Ministerios y Centro",
                    "Ratio favorable de 2 baños para 3 habitaciones",
                    "Finca cuidada con portero físico",
                ],
                cons=[
                    "Tamaño ajustado (13 m²) y precio cercano al límite máximo con gastos",
                ],
                vision_tags=[
                    "estilo_minimalista",
                    "buen_ratio_banos",
                    "finca_con_portero",
                ],
                summary=(
                    "Piso bien ubicado y con buena estética en Chamberí. La distribución con 2 baños para "
                    "3 personas compensa unos metros algo más contenidos."
                ),
                recommended_action="send",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software con contrato indefinido y trabajo híbrido. "
                "Me encaja mucho la fecha de entrada del próximo mes en vuestra habitación de Chamberí "
                "y el ambiente tranquilo de 3 personas. ¿Podría ir a verla? Mi teléfono es +34 600 000 000."
            ),
            "message_status": "pending_1click",
            "is_favorite": True,
            "got_reply": False,
        },
        {
            "id": "idealista:90000107",
            "portal": "idealista",
            "external_id": "90000107",
            "url": "https://www.idealista.com/inmueble/90000107/",
            "title": "Habitación tranquila con gran armario en Moncloa-Aravaca",
            "price_eur": 540,
            "zone": "Moncloa-Aravaca",
            "address": "Distrito Moncloa-Aravaca, Madrid",
            "size_m2": 14.0,
            "num_rooms": 4,
            "floor": "3ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación luminosa en zona residencial muy tranquila de Moncloa-Aravaca. "
                "Cama de 135, escritorio junto a la ventana y armario de tres puertas. "
                "Piso amplio con salón comedor independiente y cocina renovada. "
                "Convivencia respetuosa con otros tres profesionales jóvenes."
            ),
            "photo_urls": [DEMO_PHOTOS["retiro"], DEMO_PHOTOS["common"], DEMO_PHOTOS["arganzuela"]],
            "advertiser_name": "Propietario Particular",
            "advertiser_type": "particular",
            "raw_attributes": [
                "14 m²",
                "Armario 3 puertas",
                "Salón independiente",
                "Cocina renovada",
            ],
            "published_text": "Hace 8 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=82,
                estimated_bills_eur=45,
                real_total_eur=585,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=81,
                price_value_score=85,
                location_score=80,
                room_quality_score=82,
                vibe_score=80,
                estimated_total_eur=585,
                pros=[
                    "Buen margen presupuestario (585 € estimados todo incluido)",
                    "Almacenamiento generoso y salón independiente luminoso",
                    "Barrio tranquilo con parques cercanos",
                ],
                cons=[
                    "Piso de 4 habitaciones, aunque con espacios comunes amplios",
                ],
                vision_tags=[
                    "armario_grande",
                    "entorno_tranquilo",
                    "salon_independiente",
                ],
                summary=(
                    "Opción equilibrada en Moncloa-Aravaca con buen precio y habitación funcional "
                    "para estudiar o teletrabajar cómodamente."
                ),
                recommended_action="send",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software en modalidad híbrida con contrato indefinido. "
                "Busco una habitación tranquila para 6-12 meses y vuestra propuesta en Moncloa-Aravaca "
                "me gusta mucho por el espacio y el ambiente respetuoso. "
                "¿Seguirá disponible para visita? WhatsApp: +34 600 000 000."
            ),
            "message_status": "sent",
            "is_favorite": False,
            "got_reply": True,
        },
        {
            "id": "idealista:90000108",
            "portal": "idealista",
            "external_id": "90000108",
            "url": "https://www.idealista.com/inmueble/90000108/",
            "title": "Habitación soleada en piso con patio interior cuidado en Retiro",
            "price_eur": 550,
            "zone": "Retiro",
            "address": "Distrito Retiro, Madrid",
            "size_m2": 12.5,
            "num_rooms": 3,
            "floor": "4ª planta interior luminoso",
            "exterior": False,
            "description": (
                "Habitación muy silenciosa orientada a patio de manzana amplio y luminoso. "
                "Equipada con cama doble, escritorio compacto y calefacción central. "
                "Piso de 3 dormitorios compartido con dos chicas trabajadoras, ambiente muy ordenado."
            ),
            "photo_urls": [DEMO_PHOTOS["retiro"], DEMO_PHOTOS["common"], DEMO_PHOTOS["chamberi"]],
            "advertiser_name": "Particular",
            "advertiser_type": "particular",
            "raw_attributes": [
                "12,5 m²",
                "Patio de manzana luminoso",
                "Calefacción central",
                "3 habitaciones",
            ],
            "published_text": "Hace 9 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=79,
                estimated_bills_eur=45,
                real_total_eur=595,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=79,
                price_value_score=82,
                location_score=87,
                room_quality_score=75,
                vibe_score=81,
                estimated_total_eur=595,
                pros=[
                    "Silencio absoluto al dar a un patio de manzana amplio en 4ª planta",
                    "Ubicación destacada en Retiro por debajo de 600 € totales",
                ],
                cons=[
                    "No es exterior a calle y el escritorio es algo compacto",
                ],
                vision_tags=[
                    "patio_luminoso",
                    "muy_silencioso",
                    "piso_ordenado",
                ],
                summary=(
                    "Buena opción si se prioriza el silencio nocturno y la ubicación en Retiro, "
                    "conviene confirmar en visita las dimensiones reales del escritorio."
                ),
                recommended_action="review",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software en modelo híbrido. Me interesa mucho "
                "la habitación en Retiro por la tranquilidad del piso y la zona. Busco estancia de 6-12 meses. "
                "¿Sería posible verla esta semana? Contacto: +34 600 000 000. ¡Gracias!"
            ),
            "message_status": "pending_1click",
            "is_favorite": False,
            "got_reply": False,
        },
        {
            "id": "badi:badi-demo-09",
            "portal": "badi",
            "external_id": "badi-demo-09",
            "url": "https://badi.com/es/s/madrid/habitacion-demo-09",
            "title": "Habitación moderna cerca de Nuevos Ministerios en Tetuán",
            "price_eur": 495,
            "zone": "Tetuán",
            "address": "Distrito Tetuán, Madrid",
            "size_m2": 12.0,
            "num_rooms": 4,
            "floor": "2ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación práctica y recién amueblada a 10 minutos caminando del eje financiero. "
                "Cama de 135, escritorio plegable, buena iluminación y fibra óptica incluida. "
                "Gastos de luz y gas aparte (~45 €/mes)."
            ),
            "photo_urls": [DEMO_PHOTOS["arganzuela"], DEMO_PHOTOS["common"], DEMO_PHOTOS["salamanca"]],
            "advertiser_name": "Piso Compartido Tetuán",
            "advertiser_type": "particular",
            "raw_attributes": [
                "12 m²",
                "Fibra incluida",
                "Cerca Nuevos Ministerios",
                "Recién amueblada",
            ],
            "published_text": "Hace 10 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=78,
                estimated_bills_eur=45,
                real_total_eur=540,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=77,
                price_value_score=86,
                location_score=78,
                room_quality_score=74,
                vibe_score=75,
                estimated_total_eur=540,
                pros=[
                    "Precio muy competitivo (540 € totales) a pie de Nuevos Ministerios",
                    "Mobiliario nuevo y fibra incluida",
                ],
                cons=[
                    "Superficie más justa (12 m²) y piso de 4 habitaciones sin salón grande",
                ],
                vision_tags=[
                    "buena_conexion_trabajo",
                    "mobiliario_nuevo",
                    "precio_ajustado",
                ],
                summary=(
                    "Alternativa económica muy próxima al nodo de transporte de Nuevos Ministerios, "
                    "funcional aunque con zonas comunes más modestas."
                ),
                recommended_action="review",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software con contrato indefinido. "
                "Trabajo cerca de Nuevos Ministerios en modalidad híbrida y vuestra habitación en Tetuán "
                "me viene genial por ubicación y precio. ¿Podemos agendar una visita? Tel: +34 600 000 000."
            ),
            "message_status": "sent",
            "is_favorite": False,
            "got_reply": False,
        },
        {
            "id": "idealista:90000110",
            "portal": "idealista",
            "external_id": "90000110",
            "url": "https://www.idealista.com/inmueble/90000110/",
            "title": "Habitación con baño compartido solo con 1 persona en Chamartín",
            "price_eur": 620,
            "zone": "Chamartín",
            "address": "Distrito Chamartín, Madrid",
            "size_m2": 13.0,
            "num_rooms": 3,
            "floor": "5ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación luminosa en finca representativa de Chamartín. Baño compartido únicamente "
                "con otro compañero, calefacción central incluida en el alquiler y cocina equipada. "
                "Ambiente muy tranquilo, ideal para profesionales."
            ),
            "photo_urls": [DEMO_PHOTOS["salamanca"], DEMO_PHOTOS["common"], DEMO_PHOTOS["chamberi"]],
            "advertiser_name": "Propietario Particular",
            "advertiser_type": "particular",
            "raw_attributes": [
                "13 m²",
                "Calefacción incluida",
                "5ª planta",
                "Baño compartido x2",
            ],
            "published_text": "Hace 11 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=76,
                estimated_bills_eur=30,
                real_total_eur=650,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=75,
                price_value_score=72,
                location_score=80,
                room_quality_score=77,
                vibe_score=76,
                estimated_total_eur=650,
                pros=[
                    "Calefacción central incluida y buena altura de 5ª planta",
                    "Baño compartido entre solo dos personas",
                ],
                cons=[
                    "Presupuesto al límite (650 € con luz/internet)",
                    "Falta escritorio amplio en las fotos actuales",
                ],
                vision_tags=[
                    "calefaccion_incluida",
                    "finca_tranquila",
                    "requiere_escritorio",
                ],
                summary=(
                    "Piso cuidado en Chamartín con buen confort térmico, aunque justo de presupuesto "
                    "y pendiente de confirmar si cabe un escritorio más amplio."
                ),
                recommended_action="review",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software con contrato indefinido. "
                "Busco piso tranquilo en Chamartín para 6-12 meses. ¿Sabéis si cabría un escritorio "
                "estándar en la habitación? Si está disponible, me encantaría visitarla. Tel: +34 600 000 000."
            ),
            "message_status": "pending_1click",
            "is_favorite": False,
            "got_reply": False,
        },
        {
            "id": "idealista:90000111",
            "portal": "idealista",
            "external_id": "90000111",
            "url": "https://www.idealista.com/inmueble/90000111/",
            "title": "Habitación individual económica en finca joven de Arganzuela",
            "price_eur": 485,
            "zone": "Arganzuela",
            "address": "Distrito Arganzuela, Madrid",
            "size_m2": 11.0,
            "num_rooms": 3,
            "floor": "1ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación acogedora con cama individual de 105 cm, escritorio y armario empotrado. "
                "Urbanización con zonas verdes comunes y buena comunicación en metro. "
                "Gastos aparte (~45 €/mes)."
            ),
            "photo_urls": [DEMO_PHOTOS["arganzuela"], DEMO_PHOTOS["common"], DEMO_PHOTOS["centro"]],
            "advertiser_name": "Particular",
            "advertiser_type": "particular",
            "raw_attributes": [
                "11 m²",
                "Cama 105 cm",
                "Armario empotrado",
                "Urbanización",
            ],
            "published_text": "Hace 12 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=74,
                estimated_bills_eur=45,
                real_total_eur=530,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=73,
                price_value_score=84,
                location_score=75,
                room_quality_score=69,
                vibe_score=73,
                estimated_total_eur=530,
                pros=[
                    "Precio total muy contenido (530 €/mes estimados)",
                    "Solo 3 compañeros y urbanización tranquila",
                ],
                cons=[
                    "Primera planta y cama individual de 105 cm (preferible doble)",
                    "Algo menos de luz directa que plantas altas",
                ],
                vision_tags=[
                    "cama_individual",
                    "buen_precio",
                    "planta_baja_media",
                ],
                summary=(
                    "Opción económica y tranquila en Arganzuela; pierde puntos frente al top 5 por "
                    "tener cama individual y menor altura."
                ),
                recommended_action="review",
            ),
            "draft_message": (
                "¡Hola! Soy Alex (26), Ingeniero/a de Software en modalidad híbrida. "
                "Busco habitación tranquila para 6-12 meses y me gustaría conocer vuestro piso en Arganzuela. "
                "¿Cuándo podríamos concertar una visita? Mi WhatsApp es +34 600 000 000."
            ),
            "message_status": "pending_1click",
            "is_favorite": False,
            "got_reply": False,
        },
        {
            "id": "idealista:90000112",
            "portal": "idealista",
            "external_id": "90000112",
            "url": "https://www.idealista.com/inmueble/90000112/",
            "title": "Habitación exterior en edificio clásico de Centro (solo llamadas)",
            "price_eur": 530,
            "zone": "Centro",
            "address": "Distrito Centro, Madrid",
            "size_m2": 12.5,
            "num_rooms": 4,
            "floor": "3ª planta exterior",
            "exterior": True,
            "description": (
                "Habitación con balcón pequeño en edificio clásico del distrito Centro. "
                "Disponible desde el próximo mes para estancia mínima de 6 meses. "
                "Propietario no atiende chat del portal: contactar únicamente por llamada telefónica."
            ),
            "photo_urls": [DEMO_PHOTOS["centro"], DEMO_PHOTOS["common"], DEMO_PHOTOS["chamberi"]],
            "advertiser_name": "Propietario Centro",
            "advertiser_type": "particular",
            "raw_attributes": [
                "12,5 m²",
                "Balcón",
                "Solo teléfono",
                "Disponible próximo mes",
            ],
            "published_text": "Hace 14 horas",
            "triage": TriageResult(
                passed=True,
                triage_score=72,
                estimated_bills_eur=45,
                real_total_eur=575,
                has_agency_fee=False,
                compatible_profile=True,
            ),
            "evaluation": DeepEvaluation(
                score=71,
                price_value_score=78,
                location_score=86,
                room_quality_score=68,
                vibe_score=67,
                estimated_total_eur=575,
                pros=[
                    "Buena relación precio-ubicación en Centro (575 € estimados)",
                    "Balcón exterior con ventilación directa",
                ],
                cons=[
                    "El anunciante bloquea mensajes por chat y solo acepta llamadas",
                    "Mobiliario algo antiguo respecto a opciones mejor puntuadas",
                ],
                vision_tags=[
                    "balcon_pequeno",
                    "estilo_clasico",
                    "contacto_solo_telefono",
                ],
                summary=(
                    "Ubicación interesante por precio, pero requiere contacto telefónico manual "
                    "y actualización menor de mobiliario."
                ),
                recommended_action="review",
            ),
            "draft_message": (
                "Hola, soy Alex (26), Ingeniero/a de Software con contrato indefinido. "
                "Llamo en relación a la habitación disponible en Centro para estancia de 6-12 meses."
            ),
            "message_status": "not_sendable",
            "message_error": "Solo atiende llamadas telefónicas",
            "is_favorite": False,
            "got_reply": False,
        },
    ]


def _build_archive_rows(run_id: str, base_dt: datetime) -> list[tuple[Any, ...]]:
    """Generate 1,236 discarded background rows matching exact KPI and run funnel totals.

    Breakdown (added to 12 visible showcase cards = 1,248 total):
    - 17 deep_evaluated=1, message_status='sent'       -> 5 + 17 = 22 messages_sent
    - 35 deep_evaluated=1, message_status='not_queued' -> 12 + 17 + 35 = 64 evaluated_count
    - 54 triage_passed=1, deep_evaluated=0             -> 64 + 54 = 118 passed_triage
    - 224 hard_filter_passed=1, triage_passed=0        -> 118 + 224 = 342 passed_hard_filter
    - 906 hard_filter_passed=0                         -> 342 + 906 = 1248 total_scraped
    """
    districts = [
        "Chamberí",
        "Retiro",
        "Centro",
        "Salamanca",
        "Arganzuela",
        "Moncloa-Aravaca",
        "Tetuán",
        "Chamartín",
    ]
    reject_reasons_hf = [
        "Precio superior al máximo (650 EUR/mes)",
        "Excluido por palabra clave: sin ventana",
        "Estancia mínima obligatoria >= 12 meses",
        "Solo se admiten estudiantes",
    ]
    reject_reasons_triage = [
        "Gastos estimados elevan el total por encima de 650 EUR",
        "Comisión de agencia equivalente a 1 mensualidad",
        "Piso interior con ventilación insuficiente",
        "Convivencia incompatible con perfil tranquilo",
    ]

    rows: list[tuple[Any, ...]] = []
    discovered_iso = (base_dt + timedelta(minutes=2)).isoformat()
    updated_iso = (base_dt + timedelta(minutes=25)).isoformat()
    sent_iso = (base_dt + timedelta(minutes=22)).isoformat()

    def _make_row(
        idx: int,
        *,
        hard_filter_passed: int,
        hard_filter_reason: str,
        triage_passed: int | None,
        triage_score: int | None,
        triage_reason: str,
        deep_evaluated: int,
        deep_score: int,
        message_status: str,
        sent_at: str | None,
    ) -> tuple[Any, ...]:
        portal = "idealista" if idx % 3 != 0 else "badi"
        zone = districts[idx % len(districts)]
        ext_id = f"99{idx:06d}"
        listing_id = f"{portal}:{ext_id}"
        price = 520 + (idx % 12) * 20 if hard_filter_passed else 680 + (idx % 8) * 35
        url = (
            f"https://www.idealista.com/inmueble/{ext_id}/"
            if portal == "idealista"
            else f"https://badi.com/es/s/madrid/habitacion-archivo-{ext_id}"
        )
        title = f"Habitación archivada en {zone} (#{idx})"
        desc = f"Anuncio histórico procesado durante el barrido nocturno en {zone}."
        fp = _compute_fingerprint(zone, price, desc)
        return (
            listing_id,
            portal,
            ext_id,
            url,
            title,
            price,
            zone,
            f"Distrito {zone}, Madrid",
            11.0 + (idx % 5),
            3 + (idx % 2),
            "2ª planta",
            1 if idx % 2 == 0 else 0,
            desc,
            "[]",
            "",
            "Particular",
            "particular",
            "[]",
            "Hace 1 día",
            discovered_iso,
            1 if deep_evaluated else 0,
            fp,
            hard_filter_passed,
            hard_filter_reason,
            triage_passed,
            triage_score,
            40,
            price + 40,
            0,
            1 if triage_passed else 0,
            triage_reason,
            deep_evaluated,
            deep_score,
            deep_score,
            deep_score,
            deep_score,
            deep_score,
            price + 40 if deep_evaluated else 0,
            "[]",
            "[]",
            "[]",
            "Anuncio descartado/archivado tras evaluación." if deep_evaluated else "",
            "skip" if deep_evaluated else "",
            "",
            message_status,
            "",
            sent_at,
            run_id,
            0,  # is_favorite
            1,  # is_discarded
            0,  # got_reply
            updated_iso,
        )

    counter = 1
    for _ in range(17):
        rows.append(
            _make_row(
                counter,
                hard_filter_passed=1,
                hard_filter_reason="",
                triage_passed=1,
                triage_score=74,
                triage_reason="",
                deep_evaluated=1,
                deep_score=68,
                message_status="sent",
                sent_at=sent_iso,
            )
        )
        counter += 1

    for _ in range(35):
        rows.append(
            _make_row(
                counter,
                hard_filter_passed=1,
                hard_filter_reason="",
                triage_passed=1,
                triage_score=71,
                triage_reason="",
                deep_evaluated=1,
                deep_score=62,
                message_status="not_queued",
                sent_at=None,
            )
        )
        counter += 1

    for _ in range(54):
        rows.append(
            _make_row(
                counter,
                hard_filter_passed=1,
                hard_filter_reason="",
                triage_passed=1,
                triage_score=66,
                triage_reason="",
                deep_evaluated=0,
                deep_score=0,
                message_status="not_queued",
                sent_at=None,
            )
        )
        counter += 1

    for i in range(224):
        rows.append(
            _make_row(
                counter,
                hard_filter_passed=1,
                hard_filter_reason="",
                triage_passed=0,
                triage_score=44,
                triage_reason=reject_reasons_triage[i % len(reject_reasons_triage)],
                deep_evaluated=0,
                deep_score=0,
                message_status="not_queued",
                sent_at=None,
            )
        )
        counter += 1

    for i in range(906):
        rows.append(
            _make_row(
                counter,
                hard_filter_passed=0,
                hard_filter_reason=reject_reasons_hf[i % len(reject_reasons_hf)],
                triage_passed=None,
                triage_score=None,
                triage_reason="",
                deep_evaluated=0,
                deep_score=0,
                message_status="not_queued",
                sent_at=None,
            )
        )
        counter += 1

    return rows


def _build_demo_events(run_id: str, base_dt: datetime) -> list[tuple[str, str, str, str, str]]:
    """Build 16 realistic chronological events spanning all pipeline phases."""
    specs = [
        (0, "INFO", "harvest", "Inicio de barrido nocturno multiportal en 8 distritos de Madrid."),
        (2, "INFO", "harvest", "Idealista MCP + Playwright: capturados 912 anuncios brutos en zonas objetivo."),
        (4, "INFO", "harvest", "Badi harvester: capturados 336 anuncios adicionales (total=1248, nuevos=386)."),
        (6, "INFO", "hard_filter", "Filtro determinista aplicado sobre 1248 anuncios: 342 superan presupuesto y requisitos."),
        (7, "WARNING", "hard_filter", "Descartados 906 anuncios por precio > 650 €, sin ventana o estancia >= 12 meses."),
        (9, "INFO", "fast_triage", "Triaje rápido con Haiku completado: 118 candidatos compatibles (224 descartados por gastos/agencia)."),
        (11, "INFO", "enrich_details", "Enriquecimiento completo de fichas y descarga de galería fotográfica para 118 candidatos."),
        (13, "INFO", "deep_eval", "Iniciando evaluación multimodal (visión + texto + calibración de preferencias) sobre top 64."),
        (16, "INFO", "deep_eval", "Evaluación profunda completada: 64 analizados; 12 candidatos destacados (score 71-94)."),
        (18, "INFO", "draft_messages", "Redactados borradores personalizados en español para perfil Alex (Ingeniero/a de Software)."),
        (19, "INFO", "draft_messages", "Top 1: Chamberí (94/100) y Retiro (92/100) preparados con gancho específico de anuncio."),
        (21, "INFO", "dispatch_messages", "Envío automático controlado con pausas humanas: 22 mensajes enviados sin bloqueos."),
        (23, "INFO", "dispatch_messages", "6 candidatos de revisión manual quedan listos en cola 1-Click para confirmación matinal."),
        (24, "WARNING", "dispatch_messages", "Anuncio idealista:90000112 marcado como 'Solo atiende llamadas telefónicas' (not_sendable)."),
        (26, "INFO", "dispatch_messages", "Detectadas 4 respuestas iniciales en bandeja de entrada de portales."),
        (28, "INFO", "finalize", "Ciclo nocturno finalizado correctamente. KPIs y panel de control matinal actualizados."),
    ]
    return [
        ((base_dt + timedelta(minutes=offset)).isoformat(), run_id, level, phase, message)
        for offset, level, phase, message in specs
    ]


def seed_demo_database(reset: bool = True) -> dict[str, Any]:
    """Populate data/madrid_rooms.db with sanitized showcase data and return KPI summary."""
    db = get_db()

    if not reset:
        with db._lock:
            existing = db._conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
        if existing > 0:
            kpis = db.get_kpis()
            latest = kpis.get("latest_run") or {}
            return {
                "seeded": False,
                "reset": False,
                "run_id": latest.get("run_id", ""),
                "visible_listings": len(db.get_listings(include_discarded=False)),
                "events_logged": len(db.get_recent_events(limit=100)),
                **kpis,
            }

    if reset:
        with db._lock:
            db._conn.execute("DELETE FROM listings")
            db._conn.execute("DELETE FROM night_runs")
            db._conn.execute("DELETE FROM events_log")
            db._conn.commit()

    base_dt = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=5)
    started_iso = base_dt.isoformat()
    finished_iso = (base_dt + timedelta(minutes=28, seconds=38)).isoformat()

    run_id = db.create_run()
    db.update_run(
        run_id,
        started_at=started_iso,
        finished_at=finished_iso,
        status="completed",
        current_phase="done",
        total_scraped=1248,
        new_listings=386,
        passed_hard_filter=342,
        passed_triage=118,
        deep_evaluated=64,
        messages_sent=22,
        messages_pending_1click=6,
        captcha_paused=False,
        last_error="",
    )

    showcase_specs = _build_showcase_specs()
    for idx, spec in enumerate(showcase_specs):
        discovered_iso = (base_dt + timedelta(minutes=2, seconds=idx * 10)).isoformat()
        listing = RoomListing(
            id=spec["id"],
            portal=spec["portal"],
            external_id=spec["external_id"],
            url=spec["url"],
            title=spec["title"],
            price_eur=spec["price_eur"],
            zone=spec["zone"],
            address=spec["address"],
            size_m2=spec["size_m2"],
            num_rooms=spec["num_rooms"],
            floor=spec["floor"],
            exterior=spec["exterior"],
            description=spec["description"],
            photo_urls=spec["photo_urls"],
            contact_phone="",
            advertiser_name=spec["advertiser_name"],
            advertiser_type=spec["advertiser_type"],
            raw_attributes=spec["raw_attributes"],
            published_text=spec["published_text"],
            discovered_at=discovered_iso,
            details_enriched=True,
        )
        db.upsert_listing(listing, run_id=run_id)
        db.mark_hard_filter(listing.id, passed=True, reason="")
        db.update_triage(listing.id, spec["triage"])
        db.update_evaluation(listing.id, spec["evaluation"])
        db.update_draft_message(listing.id, spec["draft_message"], queue_for_send=False)

        msg_status = spec["message_status"]
        sent_at = (
            (base_dt + timedelta(minutes=21, seconds=idx * 25)).isoformat()
            if msg_status == "sent"
            else None
        )
        db.update_message_status(
            listing.id,
            status=msg_status,
            error=spec.get("message_error", ""),
            sent_at=sent_at,
        )
        db.update_user_flags(
            listing.id,
            is_favorite=spec["is_favorite"],
            is_discarded=False,
            got_reply=spec["got_reply"],
        )

    archive_rows = _build_archive_rows(run_id, base_dt)
    demo_events = _build_demo_events(run_id, base_dt)

    with db._lock:
        db._conn.executemany(
            """
            INSERT INTO listings (
                id, portal, external_id, url, title, price_eur, zone, address,
                size_m2, num_rooms, floor, exterior, description, photo_urls_json,
                contact_phone, advertiser_name, advertiser_type, raw_attributes_json,
                published_text, discovered_at, details_enriched, fingerprint,
                hard_filter_passed, hard_filter_reason, triage_passed, triage_score,
                estimated_bills_eur, real_total_eur, has_agency_fee, compatible_profile,
                triage_reason, deep_evaluated, deep_score, price_value_score,
                location_score, room_quality_score, vibe_score, estimated_total_eur,
                pros_json, cons_json, vision_tags_json, ai_summary, recommended_action,
                draft_message, message_status, message_error, sent_at, run_id,
                is_favorite, is_discarded, got_reply, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?
            )
            """,
            archive_rows,
        )
        db._conn.executemany(
            """
            INSERT INTO events_log (timestamp, run_id, level, phase, message)
            VALUES (?, ?, ?, ?, ?)
            """,
            demo_events,
        )
        db._conn.commit()

    kpis = db.get_kpis()
    return {
        "seeded": True,
        "reset": reset,
        "run_id": run_id,
        "visible_listings": len(showcase_specs),
        "events_logged": len(demo_events),
        **kpis,
    }
