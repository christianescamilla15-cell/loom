# Loom

**Procesos largos con pasos de IA que sobreviven a una caída, no pagan dos veces, esperan a una persona y no gastan de más.**

[Read it in English](README.md) · [Desconéctalo tú](https://ch-demo-loom.vercel.app/?lang=es)

Llega una factura. Un modelo la lee, una persona la aprueba, se paga y se le avisa al proveedor. Si el programa se muere mientras
paga, un script no sabe si pagó. Volver a empezar paga otra vez; guardar el avance después de cada paso también, porque la caída
puede tocar entre el pago y la nota que lo dice.

Matamos el mismo proceso en cada punto donde puede morir, lo encendimos otra vez y lo volvimos a matar:

| | Parejas de muertes | Pagó dos veces | Tuvo que mirar una persona |
|---|---:|---:|---:|
| Un script que vuelve a empezar | 36 | 27 | 0 |
| Un script que guarda su avance | 140 | 34 | 0 |
| **Loom** | **3,029** | **0** | 840 |

Todos los procesos terminaron y todos pagaron. La última columna es el precio: cuando se muere haciendo algo que no se puede
deshacer, Loom pregunta en lugar de adivinar. Las cifras están en [lab/deaths.json](lab/deaths.json) y `python -m lab.deaths` las
vuelve a sacar.

## Cómo se ve

```python
from loom import Engine, Flow, Postgres, usd, work

flow = Flow("invoice", version=1)


@flow.step(cost=usd("0.03"))  # lo más que puede costar un intento
def read(job):
    answer = ask_a_model(job.input["file"])
    job.spent(answer.cost)
    return answer.data


@flow.ask(after=read, answer=3 * 24 * 3600)  # tres días para decir sí o no
def approve(job):
    return {"pay": job[read]["total"], "to": job[read]["supplier"]}


@flow.step(after=approve, once=True)  # no se puede deshacer
def pay(job):
    return bank.pay(**job[approve], key=job.key)


engine = Engine(Postgres("postgresql://..."), [flow])
engine.start("invoice", "F-1041", {"file": "F-1041.pdf"}, who="ana", budget=usd("0.10"))
work(engine, "worker-1")  # cuantos quieras, en cuantas máquinas quieras
```

El ejemplo completo, con una respuesta grabada para que no cueste nada, está en [examples/invoice.py](examples/invoice.py):

```bash
pip install -e .
export LOOM_APP=examples.invoice:app
loom create
loom --who ana start invoice F-1041 '{"file": "F-1041.pdf", "supplier": "Aceros del Norte"}' --budget 0.10
loom work --until-idle
loom waiting                                    # la aprobación, y la marca de lo que se aprueba
loom --who luis yes PROCESO approve MARCA
```

## Qué promete

- **Lo que ya se hizo no se vuelve a hacer.** Cada resultado se guarda con el paso que lo dio, y el siguiente lo lee de ahí.
- **Lo que no se puede deshacer no se repite por una corazonada.** Si un pago quedó a medias, se detiene y le pregunta a una
  persona. Sólo un error que dice «no pasó nada» (`NotDone`) le permite intentarlo solo otra vez.
- **Un sí vale para lo que esa persona vio.** Se paga lo que se mostró, no lo que el modelo diga después. Quien inicia un proceso
  no puede aprobarlo, y el silencio nunca es un sí.
- **El dinero se aparta antes de gastarlo.** Sin presupuesto, el paso no empieza. Lo que pudo costar un intento fallido cuenta como gastado.
- **Un proceso termina con la versión con que empezó.** Una versión no puede cambiar sus pasos.
- **Quien llega tarde no cuenta.** Cada paso tiene su tiempo. Cuando se acaba, el paso se corta y su resultado ya no cambia lo resuelto.
- **Todo deja un renglón**, en la misma transacción que hace el cambio: quién, qué y cuándo.

Cada promesa tiene su prueba, en SQLite y en PostgreSQL, y [herramientas/sabotage.py](herramientas/sabotage.py) quita las 41 defensas una
por una para comprobar que alguna prueba lo nota. En otra prueba, ocho trabajadores sacan 150 procesos mientras a cada momento se
mata a uno de ellos: todos terminan y cada uno paga una vez.

## Qué no hace

- **No le pregunta al banco.** Cuando hay duda, alguien tiene que mirar. Si a quien llamas reconoce una orden repetida, dale
  `job.key`, que es la misma en cada intento, y declara el paso como repetible: entonces ya no hay nada que preguntar.
- **No corrige a la persona.** Si dice que no se pagó y sí se había pagado, se paga dos veces.
- **Un paso repetible puede pasar dos veces**, así que puede cobrarse dos veces. Por eso hay que declararlo.
- **El corte por tiempo necesita el hilo principal y Linux o macOS.** En otro lado, ponle a cada llamada su propio límite, menor que `within`.
- **No comprueba quién eres.** `who` es lo que diga tu sistema. Quien pueda escribir en la base puede cambiar la historia.
- **Lo que entra se queda escrito tal cual**: datos, resultados y errores. No pongas secretos ahí.
- **Es nuevo.** Ha corrido en pruebas, todavía no en una empresa.

Si ya usas Temporal, DBOS o Restate, quédate ahí: hacen esto y mucho más. Loom es para quien lo quiere en menos de 600 líneas que se leen de
una sentada, con el PostgreSQL que ya tiene y nada más.

## Por dentro

Cuatro archivos: [flow.py](loom/flow.py) (qué es un proceso), [engine.py](loom/engine.py) (cómo avanza), [store.py](loom/store.py)
(SQLite y PostgreSQL) y [worker.py](loom/worker.py). Por qué es así: [docs/adr](docs/adr). Cómo se opera y qué hacer cuando algo se
detiene: [docs/RUNBOOK.md](docs/RUNBOOK.md).

```bash
pip install -e '.[dev]'
pytest -m "not slow"                            # LOOM_PG=postgresql://... para la otra mitad
```

MIT. Si encuentras un hueco: [SECURITY.md](SECURITY.md).
