# Catálogo ampliado permanente — 11/12/2026

Autorizado por el usuario junto al protocolo del 12/12. Se aplica en las NUEVAS
ejecuciones del generador y enriquecimiento, nunca retrospectivamente al exportar.

## Implementación

- `analysis/market_extensions.py`, versión `market-extension-v1`: distribución
  de marcadores original para AH entero/medio/cuarto de local y visitante, BTTS
  O más de 2,5, BTTS Y más de 2,5. No multiplica marginales correlacionadas.
- AH conserva cinco resultados de pago, cuota justa 1+L/W y EV W*(cuota−1)−L,
  con W=P(gana)+P(media gana)/2 y L=P(pierde)+P(media pierde)/2. Prob mostrada
  es beneficio completo o parcial, NO no-perder. Liquidación soporta medias
  ganancias/pérdidas. AH 0/DNB, +0,5/doble oportunidad y −0,5/victoria se
  identifican como equivalentes, no selecciones independientes.
- Betano asistido admite `ah`: listas [HOME|AWAY, línea firmada DEL EQUIPO,
  cuota, etiqueta original con equipo y línea]; requiere cabecera exacta FT.
  `bo` es Sí/No del mercado O; `by` solo la selección exacta Sí y Más de 2.5.
  NO se fabrica una cuota para el complemento de las cuatro opciones del combo.
  API: solo combinación exacta o/yes 2.5; AH visitante con esquema ambiguo se
  deja sin mapear, no se deduce el signo de una cuota.
- Equipo marca en ambos tiempos, gol en cada tiempo y ambos en cada tiempo:
  Poisson temporal experimental con medias HT/FT de los mismos históricos,
  mínimo ocho pares por lado. Independencia temporal explícita, no validada.
  Revisión `market-extension-v1.1`: si alguna tasa por mitad es nula, no se
  generan estos mercados; una muestra sin eventos no prueba certeza futura.
  No se aplica un recorte porcentual para esconder un 100%. La primera revisión
  v1 se conserva y la corrección queda en un snapshot nuevo sin cambiar principales.
- Jugadores: hasta doce apariciones previas con datos; observaciones habituales
  conservadas y Gamma-Poisson experimental para goles/tiros al arco a 30/60/75/90
  minutos. Prior de posición en el equipo con >=3 compañeros de suficiente
  exposición; ocho apariciones propias y 600 minutos. Si falta cobertura, No
  calculada. No presupone titularidad, minutos, penales ni bonos por motivación.
  No confundir substitute=False con prueba de titularidad histórica.

## Límites y continuidad

Las familias nuevas permanecen en Todos los mercados / Auditoría. La política
las bloquea en principales, alternativas operativas y Telegram hasta validar
temporalmente cada familia. Jugadores sin EV, U ni mezcla en aciertos principales.
No se activan tareas, bots, BM o apuestas. La política y los valores originales
de mercados existentes no se cambian por añadir estas familias.

HTML, CSV, dashboard y fichas conservan probabilidades de liquidación y estado
exploratorio. El exportador solo lee el snapshot. SQLite conserva el documento
completo; el ledger separa principales, observaciones y experimento XI.
Cuotas: 600 segundos originales, ambas casas separadas y promociones excluidas.

Pruebas: `python -m unittest tools.test_market_extensions` y regresiones usuales.
Memoria local: `market_extensions_status_20261211`. Nunca afirmar validación
predictiva a partir de pruebas de software o de unas pocas apuestas acertadas.
