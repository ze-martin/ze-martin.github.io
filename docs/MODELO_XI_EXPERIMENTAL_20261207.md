# Prob. pick con XI — experimental

## Autorización y objetivo

El usuario pidió explícitamente que un modelo calcule el porcentaje de
cumplimiento del pick principal a partir de sus jugadores previstos, sin restar
porcentajes manuales. Se implementa un análisis paralelo, no una sustitución de
la selección operativa. La antigua instrucción de modelo experimental apagado
no impide este diagnóstico autorizado; la política de apuestas continúa intacta.

## Modelo real ajustado con datos

Poisson GLM regularizado L2 con enlace log. Dos observaciones por partido: goles
del equipo local/visitante en 90 minutos, con indicadores de equipo atacante y
defensor, competición, localía y las identidades de los 11 atacantes/11 defensores
iniciales. Attack/defence son asociaciones con goles del equipo, no contribuciones
causales ni estadísticas individuales de goles. El modelo no supone que los
once jueguen los 90 minutos: modela marcador completo condicionado al once inicial,
absorbiendo solo el comportamiento medio de sustituciones de los históricos.

La formación probable o confirmada alimenta los indicadores. La intensidad es
exp(intercepto + X*coeficientes aprendidos). Se calcula la distribución conjunta
de marcadores Poisson y se suma el evento del mismo mercado principal. No se
resta un porcentaje por jugador, no se multiplica por continuidad y no se toma
la p original como si ya incorporara un efecto de suplentes calibrado.

Se muestran dos modelos distintos. Una diferencia entre p original y p XI
no identifica exclusivamente el efecto del XI. No afirmar causalidad.

## Datos, guardas y evaluación

- Hasta 24 FT recientes por equipo (más en lotes pequeños para obtener muestra);
  solo anteriores al corte con margen de tres horas. Onces de fixtures/lineups,
  nunca el problemático substitute=False aislado. IDs/11/90 minutos validados.
- 60 partidos globales/15 fechas como guarda de entrenamiento; predicción requiere
  8 históricos por equipo y 3 titularidades por cada jugador. Umbrales provisionales,
  no elegidos para maximizar aciertos. Datos faltantes: No calculada.
- Históricos agrupados por fecha de kickoff, sin separar local/visitante del mismo
  partido entre fases. Primeros ~60% de fechas: ajuste; siguientes ~20%: alpha
  entre .001,.01,.1,1; restantes: prueba posterior independiente de la elección.
- Se comparan GLM con y sin indicadores de jugadores, cada uno con alpha elegida
  en validación. Tras medir la prueba, se reajusta el modelo final con todos los
  históricos disponibles al corte para predecir encuentros futuros. Las métricas
  publicadas corresponden al ajuste previo, no a un test independiente del refit.
- El holdout usa onces reales conocidos: NO valida la exactitud de las formaciones
  probables. No hay calibración prospectiva ni mejora causal demostrada.
- Solo mercados de goles/resultado FT soportados. Primer tiempo, córners y tarjetas
  necesitan modelos propios; no dividir tasas FT ni extrapolar.
- Once oficial prioritario; contradicciones con bajas bloquean. Dudas: escenarios
  con/sin participación sin ponderación inventada. La base no incluye dudas habilitadas.

Primer ajuste: 425 partidos, 20 descartados por falta de ambos onces. División
233/108/84. NLL XI 1,6520937 vs sin jugadores 1,6438996: no mejora global. Brier
mejoró en menos de 3,5 y total local menos de 1,5, no en los otros tres mercados
diagnosticados. No interpretar esta única muestra como validación.

## Persistencia y ejecución

`python tools/run_xi_experiment.py --source SNAPSHOT [--publish]` guarda nueva
revisión, sin modificar la original ni sus picks, mercados, probabilidades, EV
o unidades. La nota contextual nueva y xi_prediction se conservan separadamente.
`services/xi_experiment.prepare` entrena ANTES de captura final de cuotas del
protocolo; `attach` solo predice con artefacto existente. No consulta casas.

Entrenamiento/coeficientes privados: data/xi_models/TIMESTAMP/{training,model}.json.
No publicar ni deserializar modelos pickle. La proyección pública excluye
xi_model_private, y expone únicamente predicciones, escenarios y métricas.
Tabla local independiente immutable experimental_xi_prediction; nunca mezclar
con pick_snapshot ni resultados principales. Memoria: xi_experiment_FECHA.

Columna principal al lado de Prob. modelo; CSV solo en fila del principal original.
Auditoría muestra métricas y la advertencia de no mejora. Cuota justa/EV/score/U
siguen perteneciendo al modelo original, no al nuevo porcentaje experimental.

Pruebas combinadas: 75 aprobadas, incluyendo ajuste real, separación temporal,
eventos analíticos Poisson, datos ausentes, privacidad, inmutabilidad y ausencia
de influencia del experimento en la política. Dependencias opcionales en
requirements-xi.txt. Sin cambios de tareas, Telegram, BM o apuestas reales.

## Ajuste para informes del mismo día — 10/12/2026

Un informe puede conservar encuentros iniciados/finalizados sin impedir el
experimento de los demás: `pending_fixtures` limita entrenamiento/proyección a
NS futuros y registra el número excluido. No elimina filas del informe, no
genera probabilidades en vivo ni reescribe pronósticos anteriores.

Para importaciones manuales grandes, `tools/import_betano_bridge.py` admite
`--context-workers 4`: procesos independientes, con el presupuesto compartido,
sin clientes ni monkeypatch compartidos. El valor por defecto sigue siendo uno.
Refresca calendario/contexto/API antes de integrar, sin cambiar observed_at ni
la vigencia individual de 600 segundos de cada captura. Cuatro regresiones nuevas
cubren separación de estados, preservación de picks y límite de concurrencia.
