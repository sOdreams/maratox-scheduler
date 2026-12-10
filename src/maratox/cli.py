"""Línea de comandos: ``maratox <orden> ...``.

Ejemplos::

    maratox generate -n 30 --seed 1 -o out/inst.json
    maratox solve out/inst.json -o out/plan.json --time-limit 20
    maratox solve out/inst.json -o out/greedy.json --method greedy
    maratox verify out/inst.json out/plan.json
    maratox show out/inst.json out/plan.json --participant P003
    maratox replan out/inst.json out/plan.json examples/events.yaml -o out/plan2.json
    maratox bench --sizes 10,30 --seeds 0,1,2 --time-limit 20
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from .instance import InstanceError, check_instance, load_instance, load_schedule, save


def _cmd_generate(a: argparse.Namespace) -> int:
    from .generator import generate

    inst = generate(a.participants, seed=a.seed, horizon_days=a.horizon, slot_min=a.slot)
    save(inst, a.output)
    print(f"Instancia «{inst.name}» guardada en {a.output}: {len(inst.participants)} participantes, "
          f"{len(inst.tests)} pruebas, {len(inst.resources)} recursos.")
    return 0


def _cmd_check(a: argparse.Namespace) -> int:
    inst = load_instance(a.instance, strict=False)
    issues = check_instance(inst)
    for i in issues:
        print(i)
    print("Sin problemas." if not issues else f"{len(issues)} observación(es).")
    return 1 if any(i.level == "error" for i in issues) else 0


def _print_report(inst, sched) -> bool:
    from .verifier import verify

    rep = verify(inst, sched)
    m = rep.metrics
    print(f"Planificadas {m['scheduled']}/{m['tasks']} pruebas ({m['pct_scheduled']} %), "
          f"{m['pct_complete']} % de participantes con el circuito completo.")
    print(f"Viajes por participante: {m['trips_mean']} (máx. {m['trips_max']}) · "
          f"tiempo en hospital por viaje: {m['span_mean']} min · espera media: {m['wait_mean']} min · "
          f"días hasta completar: {m['days_to_complete_mean']}")
    print(f"Reglas blandas incumplidas: {m['soft_violations']} · recurso más cargado: "
          f"{m['bottleneck_utilization_pct']} %")
    if rep.violations:
        print(f"\n{len(rep.violations)} VIOLACIONES DE REGLAS OBLIGATORIAS:")
        for v in rep.violations[:30]:
            print(f"  {v}")
    else:
        print("Verificador independiente: 0 violaciones de reglas obligatorias.")
    if sched.unscheduled:
        first = sched.unscheduled[0]
        print(f"{len(sched.unscheduled)} prueba(s) sin planificar. Para ver qué relajar: "
              f"maratox why <instancia> <plan> --participant {first.participant} --test {first.test}")
    return rep.ok


def _cmd_solve(a: argparse.Namespace) -> int:
    inst = load_instance(a.instance)
    if a.method == "greedy":
        from .greedy import greedy

        sched = greedy(inst)
    else:
        from .cpsat import SolveOptions, solve

        opts = SolveOptions(time_limit_s=a.time_limit, log=a.log, **({"workers": a.workers} if a.workers else {}))
        sched = solve(inst, opts, warm_start=a.warm_start if a.warm_start != "none" else False)
        if sched.meta.get("failed"):
            print("ERROR: el solver no encontró un plan en el tiempo dado; no se ha guardado nada. "
                  "Prueba con más --time-limit.")
            return 2
    save(sched, a.output)
    print(f"Plan ({sched.method}) guardado en {a.output} en {sched.meta.get('time_s')} s.")
    return 0 if _print_report(inst, sched) else 2


def _cmd_verify(a: argparse.Namespace) -> int:
    inst = load_instance(a.instance)
    return 0 if _print_report(inst, load_schedule(a.schedule)) else 2


def _cmd_show(a: argparse.Namespace) -> int:
    from .report import agenda_by_participant, agenda_by_resource

    inst = load_instance(a.instance)
    sched = load_schedule(a.schedule)
    print(agenda_by_resource(inst, sched) if a.by_resource else agenda_by_participant(inst, sched, a.participant))
    return 0


def _cmd_import(a: argparse.Namespace) -> int:
    from .importer import ImportProblems, import_instance

    try:
        inst = import_instance(a.mapping)
    except ImportProblems as exc:
        print(exc, file=sys.stderr)
        return 1
    issues = check_instance(inst)
    for i in issues:
        print(i)
    save(inst, a.output)
    print(f"Instancia «{inst.name}» guardada en {a.output}: {len(inst.participants)} participantes, "
          f"{len(inst.tests)} pruebas, {len(inst.resources)} recursos.")
    return 1 if any(i.level == "error" for i in issues) else 0


def _cmd_import_template(a: argparse.Namespace) -> int:
    from .importer import write_template

    for path in write_template(a.folder):
        print(f"Creado {path}")
    print(f"Edita {a.folder}/mapping.yaml con los nombres de columna reales y ejecuta: "
          f"maratox import {a.folder}/mapping.yaml -o out/inst.json")
    return 0


def _cmd_serve(a: argparse.Namespace) -> int:
    from .web import App, make_server

    app = App(load_instance(a.instance), load_schedule(a.plan) if a.plan else None, time_limit=a.time_limit)
    server = make_server(app, a.host, a.port)
    print(f"Agenda en http://{a.host}:{server.server_port}  (Ctrl+C para parar)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _cmd_why(a: argparse.Namespace) -> int:
    from .explain import why

    print(why(load_instance(a.instance), load_schedule(a.schedule), a.participant, a.test))
    return 0


def _cmd_itinerary(a: argparse.Namespace) -> int:
    from .itinerary import easy_read, to_ics

    inst = load_instance(a.instance)
    sched = load_schedule(a.schedule)
    print(easy_read(inst, sched, a.participant))
    if a.ics:
        Path(a.ics).write_text(to_ics(inst, sched, a.participant), encoding="utf-8", newline="")
        print(f"Calendario guardado en {a.ics}")
    return 0


def _cmd_replan(a: argparse.Namespace) -> int:
    from .cpsat import SolveOptions
    from .replan import ReplanRequest, call_list, fmt_dt, patch_replan, replan

    inst = load_instance(a.instance)
    prev = load_schedule(a.schedule)
    req = ReplanRequest.model_validate(yaml.safe_load(Path(a.events).read_text(encoding="utf-8")))
    opts = SolveOptions(time_limit_s=a.time_limit, **({"workers": a.workers} if a.workers else {}))
    res = patch_replan(inst, prev, req) if a.method == "patch" else replan(inst, prev, req, opts)
    if res.schedule.meta.get("failed"):
        why_failed = " ".join(res.schedule.meta.get("warnings", [])) or "Prueba con más --time-limit."
        print(f"ERROR: no se pudo replanificar; no se ha guardado nada. {why_failed}")
        return 2
    save(res.schedule, a.output)
    if a.save_instance:
        save(res.instance, a.save_instance)
    meta = res.schedule.meta.get("replan", {})
    print(f"Replanificado en {res.schedule.meta.get('time_s')} s (ahora = {fmt_dt(req.now)}). "
          f"Citas ya realizadas fijadas: {meta.get('done_fixed', 0)}.")
    print(f"Cambios: {len(res.changes)} cita(s) · participantes a avisar: {len({c.participant for c in res.changes})}")
    for w in res.schedule.meta.get("warnings", []):
        print(f"AVISO: {w}")
    if res.changes:
        print("\nLISTA DE LLAMADAS")
        for line in call_list(res.instance, res.changes):
            print(line)
    print()
    return 0 if _print_report(res.instance, res.schedule) else 2


def _cmd_bench(a: argparse.Namespace) -> int:
    from .bench import run

    text = run([int(x) for x in a.sizes.split(",")], [int(x) for x in a.seeds.split(",")],
               time_limit=a.time_limit, workers=a.workers, lower_bound=not a.no_lower_bound)
    print("\n" + text)
    if a.output:
        Path(a.output).parent.mkdir(parents=True, exist_ok=True)
        Path(a.output).write_text(text + "\n", encoding="utf-8")
        print(f"\nGuardado en {a.output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="maratox", description="Planificador de itinerarios de investigación.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="genera una instancia sintética")
    g.add_argument("-n", "--participants", type=int, default=30)
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--horizon", type=int, default=35, help="días naturales")
    g.add_argument("--slot", type=int, default=5, help="minutos por slot")
    g.add_argument("-o", "--output", required=True)
    g.set_defaults(func=_cmd_generate)

    c = sub.add_parser("check", help="valida una instancia")
    c.add_argument("instance")
    c.set_defaults(func=_cmd_check)

    s = sub.add_parser("solve", help="planifica")
    s.add_argument("instance")
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--method", choices=["cpsat", "greedy"], default="cpsat")
    s.add_argument("--time-limit", type=float, default=20.0)
    s.add_argument("--workers", type=int)
    s.add_argument("--warm-start", choices=["greedy", "sequential", "none"], default="greedy")
    s.add_argument("--log", action="store_true")
    s.set_defaults(func=_cmd_solve)

    v = sub.add_parser("verify", help="verifica un plan con el verificador independiente")
    v.add_argument("instance")
    v.add_argument("schedule")
    v.set_defaults(func=_cmd_verify)

    sh = sub.add_parser("show", help="muestra la agenda")
    sh.add_argument("instance")
    sh.add_argument("schedule")
    sh.add_argument("--participant")
    sh.add_argument("--by-resource", action="store_true")
    sh.set_defaults(func=_cmd_show)

    im = sub.add_parser("import", help="importa tablas CSV/Excel con un fichero de correspondencias")
    im.add_argument("mapping")
    im.add_argument("-o", "--output", required=True)
    im.set_defaults(func=_cmd_import)

    it_ = sub.add_parser("import-template", help="crea una plantilla de tablas y correspondencias")
    it_.add_argument("folder")
    it_.set_defaults(func=_cmd_import_template)

    sv = sub.add_parser("serve", help="abre la interfaz web del coordinador")
    sv.add_argument("instance")
    sv.add_argument("--plan", help="plan ya calculado (si no, se planifica desde la página)")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--time-limit", type=float, default=10.0)
    sv.set_defaults(func=_cmd_serve)

    w = sub.add_parser("why", help="explica por qué una cita está donde está")
    w.add_argument("instance")
    w.add_argument("schedule")
    w.add_argument("--participant", required=True)
    w.add_argument("--test", required=True)
    w.set_defaults(func=_cmd_why)

    it = sub.add_parser("itinerary", help="itinerario de un participante en lectura fácil (y .ics)")
    it.add_argument("instance")
    it.add_argument("schedule")
    it.add_argument("--participant", required=True)
    it.add_argument("--ics", help="guarda además un calendario .ics")
    it.set_defaults(func=_cmd_itinerary)

    r = sub.add_parser("replan", help="aplica imprevistos y replanifica con el mínimo de cambios")
    r.add_argument("instance")
    r.add_argument("schedule")
    r.add_argument("events", help="YAML con now, events, frozen_hours, max_affected")
    r.add_argument("--method", choices=["stable", "patch"], default="stable",
                   help="stable = CP-SAT con cambios mínimos; patch = línea base manual (primer hueco libre)")
    r.add_argument("-o", "--output", required=True)
    r.add_argument("--save-instance", help="guarda la instancia con los imprevistos aplicados")
    r.add_argument("--time-limit", type=float, default=10.0)
    r.add_argument("--workers", type=int)
    r.set_defaults(func=_cmd_replan)

    b = sub.add_parser("bench", help="benchmark CP-SAT vs greedy")
    b.add_argument("--sizes", default="10,30")
    b.add_argument("--seeds", default="0,1,2")
    b.add_argument("--time-limit", type=float, default=20.0)
    b.add_argument("--workers", type=int)
    b.add_argument("--no-lower-bound", action="store_true")
    b.add_argument("-o", "--output")
    b.set_defaults(func=_cmd_bench)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except (InstanceError, ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
