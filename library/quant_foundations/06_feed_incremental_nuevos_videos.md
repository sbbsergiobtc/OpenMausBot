# Feed Incremental de Vigilancia Cuantitativa (`@Techain_Trading_Bots`)

> **Pipeline Automatizado ([`sync_new_youtube_videos.py`](file:///C:/Users/Sergio/.gemini/antigravity/scratch/techain-quant-lab/03_scripts/sync_new_youtube_videos.py)):** Este documento registra de forma automática cualquier vídeo nuevo publicado en el canal `https://www.youtube.com/@Techain_Trading_Bots/videos` (así como nuevas transcripciones recuperadas), clasificando su densidad técnica/cuantitativa (`HIGH_QUANT_VALUE`, `MEDIUM_QUANT_VALUE`, `LOW_OR_PROMOTIONAL`) y mapeando sus reglas a los módulos de `AlgrokQuant` (`jev/`).

---

## Estado Base del Sistema · `2026-11-07 23:46:16 UTC`
- **Vídeos Totales Monitorizados en Catálogo:** `119 / 119` (100% del canal actual indexado en [`catalog.json`](file:///C:/Users/Sergio/.gemini/antigravity/scratch/techain-quant-lab/00_raw_data/catalog.json)).
- **Metadatos y Descripciones Completas:** `119 / 119` extraídos en [`00_raw_data/metadata_descriptions/`](file:///C:/Users/Sergio/.gemini/antigravity/scratch/techain-quant-lab/00_raw_data/metadata_descriptions).
- **Transcripciones Completas en Caché:** `36` transcripciones íntegras + recuperación progresiva automática por lotes (`--backfill-batch 5`) en cada ciclo de ejecución.
- **Sincronización Espejo Activa:** Cada nuevo hallazgo cuantitativo se escribe simultáneamente en:
  1. [`techain-quant-lab/01_core_quant_knowledge/06_feed_incremental_nuevos_videos.md`](file:///C:/Users/Sergio/.gemini/antigravity/scratch/techain-quant-lab/01_core_quant_knowledge/06_feed_incremental_nuevos_videos.md)
  2. [`OpenMausBot/library/quant_foundations/06_feed_incremental_nuevos_videos.md`](file:///C:/Users/Sergio/Documents/Antigravity/OpenMausBot/library/quant_foundations/06_feed_incremental_nuevos_videos.md)

---
## Sincronización Incremental · `2026-11-08 20:30:05 UTC`

### [037] Can Claude AI Predict the Market? The Harsh Reality of 2026
- **Video ID:** `H2RRlzPncx4` · **Fecha Publicación:** `2026-07-30T09:00:19-07:00` · **URL:** https://www.youtube.com/watch?v=H2RRlzPncx4
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (29 impactos técnicos · 2710 palabras transcritas)
- **Módulos Impactados:** `05_gestion_riesgo_carteras`, `01_arquitectura_sistemas`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *08:01 Mito #3: Claude crea bots 100% rentables*
  - *análisis que muestran que más del 40% del código que generan estos modelos tiene vulnerabilidades o errores graves, incluso cuando se les pide explícitamente código seguro.*
  - *Cuando le pides una estrategia, te va a devolver algo que suena profesional, como por ejemplo medias móviles, RCS, bandas de Bollinger, gestión del riesgo del 2% por operación, etcétera.*
  - *El mito número tres es que Cloud crea bot 100% rentables.*
  - *El tercer mito y el más peligroso es el de los bots 100% ganadores y esas altas rentabilidades en redes sociales gracias a operar o diseñar con cloud.*
  - *En 2026 se ha normalizado el ver títulos del tipo la única manera de crear robot de trading 100% rentables con cloud o minidocumentales donde supuestos trader enseñan curvas de capital perfecta con bot de IA, le dan su dinero para que opere y obtienen rentabilidades exorbitantes e irrealistas.*
  - *Te enseño a crear un bot 100% rentable con Cloud en un fin de semana.*
  - *Los más 575% de rentabilidad suelen ser cifras sobre muestras ridículas, back test, mal hechos o directamente montaje.*

---

### [038] The Secret Behind 2,500 Tests: My Trading System Revealed
- **Video ID:** `spDENQO713E` · **Fecha Publicación:** `2026-07-28T09:00:25-07:00` · **URL:** https://www.youtube.com/watch?v=spDENQO713E
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (32 impactos técnicos · 3647 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `04_ia_y_machine_learning`, `05_gestion_riesgo_carteras`

- **Extractos Técnicos y Reglas Detectadas:**
  - *Arriesga el 1%, 50 € take profit a un ratio de 12, por ejemplo, 70 pips.*
  - *Antes de aceptar cualquier señal, mide la distancia entre la EMA del máximo y la EMA del mínimo del canal tricolor.*
  - *Si la anchura del canal es menor que 0,8 veces, el ATR no opera.*
  - *Matiz número dos, la regla del 1%, pero hay que entenderla como matemática y no como un eslogan de trading.*
  - *Arriesgando el 1%, esa racha te cuesta aproximadamente un 8% de la cuenta.*
  - *Arriesgando un 5%, la misma racha te destruye un tercio del capital y ya necesita un 50% de ganancia solo para volver al punto más o menos en el que estabas inicialmente.*
  - *Imagina un caso típico de un trader con 20,000 € al 1%.*
  - *Al 5% cae por debajo de 13,500 y probablemente abandone el sistema justo antes de que se recupere.*

---

### [039] The Only Profitable Trading Strategy by Working Only 15 Minutes a Day 🚀
- **Video ID:** `c0HIC0vBe4Y` · **Fecha Publicación:** `2026-07-25T09:00:09-07:00` · **URL:** https://www.youtube.com/watch?v=c0HIC0vBe4Y
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (86 impactos técnicos · 6320 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `05_gestion_riesgo_carteras`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *00:16:11 — Esperanza Matemática: Cómo ganar dinero con un 47% de acierto.*
  - *00:17:35 — Traduciendo los datos a dólares: Simulación real con el 1% de riesgo.*
  - *En la fase número uno veremos por qué los traders más rentables del mundo operan de forma más simple de lo que crees y el error de enfoque que tiene el 95% de los trader rets.*
  - *K Simon, fundador de Renaisance Technology, el fondo cuantitativo más rentable de la historia, con una media del 66% de retorno anual durante décadas, no usaba análisis macroeconómico, usaba patrones estadísticos repetitivos en datos históricos.*
  - *Entre el 60 y el 75% del volumen diario efectivo se concentra en tres momentos claves.*
  - *Los canales de Kelner, por su parte, calculan las bandas a partir del ATR o rango medio verdadero, que es una medida del rango medio real del movimiento del precio durante un periodo determinado.*
  - *Bandas de Bollinger periodo de 20, desviación estándar 2.0, canales de kelner con periodo de 20, multiplicador de ATR con 1.5.*
  - *En términos de ATR, si quieres orientarte, esto equivale aproximadamente de 1.0 a 1.5 en el ATR.*

---

### [040] TRADING PSYCHOLOGY: How to Lose in 1 Day What You Would Lose in 3 Weeks (And the Solution)
- **Video ID:** `zLqnxL-UuP8` · **Fecha Publicación:** `2026-07-23T09:00:07-07:00` · **URL:** https://www.youtube.com/watch?v=zLqnxL-UuP8
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (50 impactos técnicos · 4115 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `05_gestion_riesgo_carteras`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *La gestión es el 80% de la rentabilidad de tu operativa.*
  - *Dry down desde máximos, profit factor en una ventana de operaciones, racha de pérdidas, cualquier métrica que quieras vigilar.*
  - *Por ejemplo, puedes decidir que si el dryown desde máximos históricos supera el 10%, todas las estrategias se pause, no se permita abrir nuevas operaciones hasta que tú lo revises o que si encadenas cuatro operaciones perdedoras seguidas, los tamaños de posición se reduzcan automáticamente a la mitad.*
  - *que si el profit factor de los últimos 100 trades cae por debajo de uno, el sistema entre en modo defensa y solo gestione salidas sin nuevas entradas.*

---

### [041] The 83% Win Rate Bot: How to Diagnose and Fix It
- **Video ID:** `OhcnrB7Bn9A` · **Fecha Publicación:** `2026-07-21T09:00:36-07:00` · **URL:** https://www.youtube.com/watch?v=OhcnrB7Bn9A
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (48 impactos técnicos · 5857 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `04_ia_y_machine_learning`, `03_validacion_y_robustez`

- **Extractos Técnicos y Reglas Detectadas:**
  - *The 83% Win Rate Bot: How to Diagnose and Fix It*
  - *18:34 El RSI donde tú quieras: se acabó el arriba y el abajo*
  - *Es decir, datos con una calidad de modelado muy baja, decepcionante, aunque se parametrice como 100% de calidad de modelado.*
  - *porque rellenan los huecos, duplican las velas y entonces el Metatrader cuando recibe esto detecta una calidad de modelado 100%.*
  - *La última vela de una hora la repiten cuatro veces más, rellenan los tres huecos y calidad de modelado 100%.*
  - *Data institucional 100% de calidad directamente desde la institución hacia estratos.*
  - *Que este bot está sacado literalmente de una estrategia de YouTube que promete un win rate del 83% y os lo voy a subir en un vídeo, evidentemente mejorada y corregida porque no ha llegado al 83%.*
  - *código nuestro 100% y tenemos una integración y optimización que no se consigue con ningún otro software del mercado porque todo es nuestro 100% lo controlamos y lo procesamos.*

---

## Sincronización Incremental · `2026-11-18 21:36:19 UTC`

### [122] Algorithmic Trading from Scratch: The path to $200k with my 32 bots
- **Video ID:** `VM0F0jNr1Fg` · **Fecha Publicación:** `` · **URL:** https://www.youtube.com/watch?v=VM0F0jNr1Fg
- **Relevancia Cuantitativa:** `LOW_OR_PROMOTIONAL` (0 impactos técnicos · 0 palabras transcritas)
- **Módulos Impactados:** `general`


---

## Sincronización Incremental · `2026-11-22 20:30:32 UTC`

### [122] Gamma Exposure Audit: The Truth Behind the $1,000 a Day
- **Video ID:** `o7kAkj-cvsg` · **Fecha Publicación:** `2026-11-20T09:00:19-08:00` · **URL:** https://www.youtube.com/watch?v=o7kAkj-cvsg
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (66 impactos técnicos · 4243 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `05_gestion_riesgo_carteras`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *una correlación de -0,36 que se desploma a -0,03 en cuanto controlas la volatilidad implícita.*
  - *En 2025 se negociaron más de 15,200 millones de contratos de opciones en Estados Unidos, un 26% más que en 2024.*
  - *Dentro del SP500, el dato que más nos importa hoy, el 59% del volumen de opciones del SPX en 2025 fue 0 DTE, opciones que nacen y mueren el mismo día.*
  - *Un movimiento del 1%, $7,5 son unas 150,000 acciones.*
  - *Y en velas japonesas, un test sobre 29 acciones sueca dio tasas de acierto del 51% en patrones alcistas y del 49% en bajistas.*
  - *Pero esas cifras son en realidad entre el 0,04% y el 0,17% de la liquidez diaria estimada de los futuros del SP.*
  - *Una captura de profit and loss no enseña la distribución completa, ni los costes, ni el eslipaje, ni el tamaño de las colas y el famoso ratio un o dos tampoco es garantía.*
  - *Si solo aciertas el 30%, tu esperanza es 0,3 * 2 - 0,7 por 1.*

---

### [123] The real path from an idea to a trading bot that moves real money
- **Video ID:** `VM0F0jNr1Fg` · **Fecha Publicación:** `2026-11-17T09:00:01-08:00` · **URL:** https://www.youtube.com/watch?v=VM0F0jNr1Fg
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (66 impactos técnicos · 3104 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `03_validacion_y_robustez`, `05_gestion_riesgo_carteras`

- **Extractos Técnicos y Reglas Detectadas:**
  - *un + 6,08% con un draedown máximo del 0,65% en el periodo.*
  - *Parece tan absurdo que nadie lo utiliza, pero funciona 100%.*
  - *En minuto ves una curva de equity, dry, profit factor y la lista completa de operaciones.*
  - *Si pruebas 100 configuraciones independientes con un nivel de confianza del 5%, la probabilidad de que al menos una parezca ganadora por puro azar es del 99.4%.*
  - *Somete la estrategia a un embudo de filtros sobre varios activos con Montecarlo y devuelve un veredicto por activo, sólido, neutral frágil.*
  - *Esta cuenta arranca a principios de 2021 y acumula un + 577% con un dedown máximo del 4,38% en todo el periodo.*
  - *Un estudio midió que durante el peor 1% de caída de la bolsa americana, la correlación con bolsa de fuera de Estados Unidos subió hasta el + 87%.*
  - *Si mover un parámetro un 5% lo mata, estaba muerto ya.*

---

### [047] How many challenges have you bought? This BOT prevents the next one in 2026
- **Video ID:** `JbOHRLelZfc` · **Fecha Publicación:** `2026-07-07T09:00:21-07:00` · **URL:** https://www.youtube.com/watch?v=JbOHRLelZfc
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (66 impactos técnicos · 3142 palabras transcritas)
- **Módulos Impactados:** `05_gestion_riesgo_carteras`, `01_arquitectura_sistemas`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *10:01  Sensor 4 · ADX mayor a 25 + GO / NO-GO*
  - *13:57  La gestión de salida: trailing stop por ATR sin Take Profit*
  - *Quieren que abras 10 operaciones al día en el DAX para que su ruido natural te arrastre rápidamente al menos 5% de límite de pérdidas diarias y vuelvas a comprar otro challenge.*
  - *Al operar solo a favor de este empuje macroeconómico, eliminamos el 50% de las falsas señales del mercado.*
  - *Su objetivo es arriesgar un 1% de la cuenta de fondeo para capturar tendencias masivas que nos den un 1.3, 1.5 o incluso hasta un 1.10 de beneficio.*
  - *El Chopine nos dice que además no hay mucho tráfico y el ADX es el motor del coche que lo mueve hacia delante a gran velocidad por esa autopista.*
  - *Si el ADX está por debajo de 20, vamos a pedales.*
  - *Uno, cruce alcista de la EMA rápida de 20 periodos sobre la lenta de 50.*

---

### [048] Algorithmic Trading: The Only Real Way to Beat the Market in 2026
- **Video ID:** `gj3rc1YXzMM` · **Fecha Publicación:** `2026-07-04T01:00:31-07:00` · **URL:** https://www.youtube.com/watch?v=gj3rc1YXzMM
- **Relevancia Cuantitativa:** `MEDIUM_QUANT_VALUE` (21 impactos técnicos · 1963 palabras transcritas)
- **Módulos Impactados:** `04_ia_y_machine_learning`, `05_gestion_riesgo_carteras`, `01_arquitectura_sistemas`

- **Extractos Técnicos y Reglas Detectadas:**
  - *medias móviles de 50, de 200, un RSI, el MACD, retrocesos de Fibonacci, las bandas de Bollinger, no sé qué indicador mágico que descubrió el otro día en redes sociales.*

---

### [049] 5 AI Models Voting in Real Time | The Bot That Institutions Fear in 2026
- **Video ID:** `NlVnhZ9saOc` · **Fecha Publicación:** `2026-07-02T08:00:01-07:00` · **URL:** https://www.youtube.com/watch?v=NlVnhZ9saOc
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (106 impactos técnicos · 3495 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `04_ia_y_machine_learning`, `03_validacion_y_robustez`

- **Extractos Técnicos y Reglas Detectadas:**
  - *En este vídeo construyo en directo un bot de trading con inteligencia artificial real que utiliza 5 modelos matemáticos diferentes votando en tiempo real para tomar decisiones, logrando llevar una cuenta de 1.000$ a 2.151$ (+115% de rentabilidad).*
  - *Este bote en concreto ha dado una rentabilidad del 115.1%, llevando una cuenta de tan solo $1,000 a una de 2151 y lo vamos a construir ahora mismo en directo.*
  - *Su tecnología combina una media de móvil avanzada para la dirección, el ADX para la fuerza de la tendencia, el ATR para la volatilidad y las bandas de Bollinger para evaluar la compresión del precio, entre otros.*
  - *ADX en 14, ATR en 14, bandas de Bollinger sobre 20 y las velas de confirmación en tres.*
  - *El RSI, el ATR relativo, el ADX, la posición del precio respecto a una media móvil de, por ejemplo, 20 periodos, la posición dentro de las bandas de Bollinger, el MD respecto a su línea de señal y el oscilador estocástico y el momentum de las últimas cinco velas, entre otros.*
  - *Un Luca Head de 5 barras, un movimiento mínimo del 0.1%.*
  - *Reentrenamiento cada 200 barras, umbral de compra de 0.3, umbral de venta en menos 0.3 3 y una confianza mínima del 55% para validar las operaciones.*
  - *Algunas de las métricas que analiza simultáneamente el modelo son, por ejemplo, el RSI, el MACD normalizado, el ATR relativo, el ADX y la posición de las bandas de Bollinger, por ejemplo, entre otros.*

---

### [050] The Best Trading Indicators to Be Profitable in 2026
- **Video ID:** `3vo9NI6yMjY` · **Fecha Publicación:** `2026-06-30T08:00:21-07:00` · **URL:** https://www.youtube.com/watch?v=3vo9NI6yMjY
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (79 impactos técnicos · 7116 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `04_ia_y_machine_learning`, `03_validacion_y_robustez`

- **Extractos Técnicos y Reglas Detectadas:**
  - *Por ejemplo, vamos a sacar eh un RSI y por ejemplo, pues yo que sé, un MACD, ¿no?*
  - *Todos los indicadores que están en estratos tienen una ficha interna que he desarrollado yo personalmente, por ejemplo, el RSI.*
  - *Y esa información cuando lo conectamos al nodo de fusionar, la IA accede a ella, ya sabe que está conectado un RSI, qué es lo que se tiene que valorar de ahí y qué es lo que no se tiene que valorar.*
  - *estoy eh fusionando un MACD con un RSI y me está diciendo si quieres mejorarlo para reforzarlo, añade, por ejemplo, una tendencia, eh, por ejemplo, un Suprend.*
  - *Estoy fusionando un ADX, un RSI, un Supertaker.*
  - *Bueno, con redundancia me nos referimos, por ejemplo, a un RSI y un estocástico.*
  - *miden diferentes cosas, evidentemente, pero internamente los cálculos son muy parecidos, por lo que si fusiono un RSI y un estocástico, la redundancia va a ser alta, por lo que la penalización sobre el indicador va a ser alta.*
  - *Aquí hay una diversidad de el 69% y con los indicadores que he creado da una señal de excelente.*

---

### [051] Over $100k Frozen: Why Prop Firms Reject Profitable Traders in 2026
- **Video ID:** `9P_sBUpTl3o` · **Fecha Publicación:** `2026-06-27T01:00:20-07:00` · **URL:** https://www.youtube.com/watch?v=9P_sBUpTl3o
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (76 impactos técnicos · 4032 palabras transcritas)
- **Módulos Impactados:** `05_gestion_riesgo_carteras`, `03_validacion_y_robustez`, `01_arquitectura_sistemas`

- **Extractos Técnicos y Reglas Detectadas:**
  - *De hecho, a día de hoy, si un bot me saca un 15 20% mensual de media, no me da quebraderos de cabeza en exceso y puedo seguir retirando todos los meses, ya voy a la oficina feliz toda la semana.*
  - *las mismas lógicas robustas con la que años atrás logré este 800% auditado ante notario durante el COVID-19 que te he enseñado.*
  - *Primer punto que debes entender aquí, en este mismo broker ejecuté una operativa similar, incluso muchísimo más agresiva y precisa, que me dio un 800% de rentabilidad en dos meses y tuve cero problemas para retirar todo mi dinero.*
  - *En la empresa de fondeo doblo una cuenta solo al 100% de rentabilidad y me traban y me tildan de todo bloqueándome el acceso.*
  - *Su flujo de caja real proviene de vender masivamente pruebas de evaluación o challenge con reglas estrictas o incluso absurdas como límites de pérdida diaria muy ajustado o límites de tiempo que están estadísticamente diseñadas para que el 90 95% de los traders manuales suspendan guiados por sus sesgos cognitivos.*
  - *Pero recuerda siempre que el verdadero objetivo debe ser crear y escalar tu propio capital tuyo al 100%.*
  - *Porque si no es tuyo al 100% no tienes nada, estás construyendo castillos en el aire.*
  - *A lo largo de los años he comprobado que el 90% de los traders manuales pierden porque son humanos y su entorno no les favorece.*

---

## Sincronización Incremental · `2026-11-29 20:30:32 UTC`

### [124] M1 Scalping: 3 bots, 1 cost rule, and when NOT to trade
- **Video ID:** `7CMlm7YEA5Y` · **Fecha Publicación:** `2026-11-27T09:00:09-08:00` · **URL:** https://www.youtube.com/watch?v=7CMlm7YEA5Y
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (121 impactos técnicos · 3999 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `04_ia_y_machine_learning`, `05_gestion_riesgo_carteras`

- **Extractos Técnicos y Reglas Detectadas:**
  - *El mismo bot, la misma lógica, el mismo ratio.*
  - *Sin coste necesita acertar el 40% para no perder.*
  - *El 33% de la excursión esperada se va en peaje.*
  - *Yo en mis diseños parto de un 35% y optimizo desde ahí, pero el número es tuyo.*
  - *Lo importante es que el bot lo calcula con el spread que hay en ese instante, no con el spread medio de la ficha del broker, porque a las 11 de la noche ese spread de 0.8 8 puede ser de 2.5 y con 2.5 de spread el coste relativo sube al 62%, no entra.*
  - *En un bot de trading, esa fuerza la lee el ADX.*
  - *Estado dos, rango ADX por debajo de 20, Har debajo de 0.45, volatilidad estable y un techo y un suelo que se respetan.*
  - *Antes la compresión, por ejemplo, el ATR cae a un percentil bajo y el canal Donchin se estrecha.*

---

### [125] Which Asset and Timeframe to Choose for Your First Trading Bot
- **Video ID:** `j1w5zwATp14` · **Fecha Publicación:** `2026-11-24T09:00:29-08:00` · **URL:** https://www.youtube.com/watch?v=j1w5zwATp14
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (60 impactos técnicos · 3600 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `03_validacion_y_robustez`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *La curva sube bonita con un drawdown pequeño.*
  - *Luis ve esa curva y piensa, 60% de acierto, esto funciona.*
  - *18 de 30, un 60%, si, pero con una muestra tan pequeña, la tasa de acierto real compatible con ese resultado va más o menos desde el 42 hasta el 75%.*
  - *Costes realistas, fuera de muestra y Montecarlo.*

---

### [052] Stop Losing Money: Use These 100 Trading Strategies Based on Market Regime
- **Video ID:** `07ZWOcV1tAI` · **Fecha Publicación:** `2026-06-25T08:00:31-07:00` · **URL:** https://www.youtube.com/watch?v=07ZWOcV1tAI
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (56 impactos técnicos · 2309 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `05_gestion_riesgo_carteras`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *6:24  Régimen 2 · Tendencia bajista — BR_02 (Pullback EMA20 + RSI)*
  - *10:47  Régimen 6 · Baja volatilidad — LV_13 (scalping con RSI)*
  - *11:31  Régimen 7 · Momentum — MO_08 (Squeeze + ADX)*
  - *Solo con esta matemática básica puedes equivocarte el 50% de las veces y tu cuenta seguirá creciendo y subiendo.*
  - *Vamos a abrir el catálogo de los siete regímenes de mercados y a ver cómo el 1% de los traders rentables extrae dinero en cada entorno.*
  - *Entras en largo y en lugar de un objetivo fijo, utilizas un trailing stop basado en volatilidad con el indicador ATR.*
  - *Aquí una estrategia tremendamente sólida es la BR02, la estrategia de pullback a la EMA de 20 bajista más RSI 4560.*
  - *Es un modelo de seguimiento de tendencia puro, es decir, buscamos un crucebajista clásico de la EMA D20 cruzando bajo la D50, pero la ineficiencia que explotamos es el suite spot del R6.*

---

### [053] Trading Bots 2026: The Inconvenient Truth Nobody Tells You and How to Get Started Correctly
- **Video ID:** `htA4TKGW9qE` · **Fecha Publicación:** `2026-06-23T08:00:19-07:00` · **URL:** https://www.youtube.com/watch?v=htA4TKGW9qE
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (52 impactos técnicos · 2881 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `04_ia_y_machine_learning`, `05_gestion_riesgo_carteras`

- **Extractos Técnicos y Reglas Detectadas:**
  - *Distintas fuentes serias estiman que entre el 60 y el 75% del volumen en acciones de Estados Unidos, Europa y las grandes bolsas asiáticas se ejecutaron ya mediante algún tipo de algoritmo u orden electrónica avanzada.*
  - *En Forex, bancos que reportan al bis que cerca del 75% del mercado spot se ejecuta ya de forma algorítmica.*
  - *Da igual si te quedas con el 60, el 70 o el 75%.*
  - *En acciones de Estados Unidos, la cuota de volumen de los trader retail prácticamente se duplicó desde 2020, llegando a pico del 25% del volumen total y estabilizándose en torno al 1820%.*
  - *Te pongo un ejemplo real, una estrategia mediocre con un 45% de acierto, prácticamente de break even, simple y típica de retail.*
  - *Solo haciendo eso, el porcentaje de acierto se fue por encima del 60% y la curva pasó de ser un serrucho casi plano a una pendiente positiva sostenida.*
  - *No te voy a prometer un 63% exacto, porque cada sistema es diferente.*

---

### [054] The 4 Exact Phases Every Trader Goes Through in 2026
- **Video ID:** `eJH0aA0vauo` · **Fecha Publicación:** `2026-06-20T01:00:06-07:00` · **URL:** https://www.youtube.com/watch?v=eJH0aA0vauo
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (27 impactos técnicos · 2666 palabras transcritas)
- **Módulos Impactados:** `01_arquitectura_sistemas`, `05_gestion_riesgo_carteras`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *La verdad del trading es que no es una tarea sencilla, y el 90% de los traders no logran ser rentables debido a errores en trading que pueden ser evitados con la educación y la práctica adecuadas.*
  - *Y en este vídeo te voy a explicar las cuatro fases exactas por las que pasa todo trader y entenderás por qué el 90% se queda atrapado en las dos primeras y qué tiene que cambiar en tu cabeza para llegar a la última y poder ser rentable.*
  - *Cuando yo empecé en el trading, no existían los re de Instagram, ni los canales de Telegram prometiéndote señales con un 90% de acierto, ni los gurús del trading estaban masificados por todas las redes sociales, pero la trampa era la misma.*
  - *El primer nivel es el más peligroso y es el que hemos vivido el 100% de nosotros.*
  - *Te preocupa si tu sistema mantiene su ventaja estadística, si la correlación entre tu bot está equilibrada y si tu dry máximo está dentro de los parámetros permitidos.*

---

### [055] Why Your $100 Account Isn't Growing (And the Uncomfortable Truth About Why You're Failing)
- **Video ID:** `cZ91mUw5jd0` · **Fecha Publicación:** `2026-06-18T08:00:17-07:00` · **URL:** https://www.youtube.com/watch?v=cZ91mUw5jd0
- **Relevancia Cuantitativa:** `MEDIUM_QUANT_VALUE` (20 impactos técnicos · 2576 palabras transcritas)
- **Módulos Impactados:** `05_gestion_riesgo_carteras`, `01_arquitectura_sistemas`, `04_ia_y_machine_learning`

- **Extractos Técnicos y Reglas Detectadas:**
  - *Quieren invertir sus $100 y arriesgar el 50% en una sola operación porque quieren una ganancia grande, instantánea.*
  - *Si hoy tu sistema pierde un 2% de tu cuenta, pero te mantiene fiel a tu ventaja matemática, lo recuperarás con el tiempo sin riesgos excesivos.*
  - *Tenían un 60% de acierto, pero sus pérdidas eran el doble porque entraban en pánico, cerraban antes o movían el stop loss.*

---

### [056] Auditoría Notarial: La estrategia de trading que me hizo ganar de 1.000€ a 1 MILLÓN
- **Video ID:** `QB4ooOWjKyI` · **Fecha Publicación:** `2026-06-16T08:00:30-07:00` · **URL:** https://www.youtube.com/watch?v=QB4ooOWjKyI
- **Relevancia Cuantitativa:** `HIGH_QUANT_VALUE` (26 impactos técnicos · 2781 palabras transcritas)
- **Módulos Impactados:** `05_gestion_riesgo_carteras`, `04_ia_y_machine_learning`, `01_arquitectura_sistemas`

- **Extractos Técnicos y Reglas Detectadas:**
  - *Y aquí es donde el 90% de los youtubers de trading te pondrían una grabación de pantalla de su supuesto broker enseñando beneficios y retirada.*
  - *Decidí emprender el camino de ser totalmente independiente y crear mi propio capital, 100% mío.*
  - *Aquí se registran todos los trades de todos los bots que hay en esa cuenta y puedo ver rápidamente ratios como el win rate, profit factor, spec payoff, etcétera.*
  - *Para llegar a ganar 120,000 € en un año con este único algoritmo, tienes que soportar la fase donde la varianza estadística es negativa y debes hacerlo sin intervenir en el código, siempre que todo siga dentro de los parámetros de Montecarlo y la normalidad.*
  - *El algoritmo espera a que un oscilador como el RSI llegue a niveles extremos.*
  - *Si el bot detecta que la desviación es de más tr sigmas, pero el RSI horario, por ejemplo, cae por debajo de su media móvil, detecta pérdida de tracción.*
  - *A lo largo de los años, he comprobado que en torno al 90% de los traders manuales pierden porque son humanos, tienen miedo, avaricia, inseguridad y dudas.*

---

