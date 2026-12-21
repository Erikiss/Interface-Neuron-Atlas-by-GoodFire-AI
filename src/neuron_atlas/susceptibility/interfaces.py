import json
from pathlib import Path
from typing import Literal

import typer
from fastapi import APIRouter, Depends, Response

from .experiments import ingest_experiment
from .index import EXAMPLE, SAMPLE, Index, Query, serialize


def router(index: Index):
    routes = APIRouter(prefix="/api/v1/susceptibility", tags=["Pythia"])
    routes.get("/runs")(index.runs)
    routes.get("/clusters/{cluster}")(index.detail)
    routes.get("/compare")(index.compare)
    routes.get("/experiments")(index.experiments)

    @routes.get("/search")
    def search(query: Query = Depends()):
        return list(index.search(query))

    @routes.get("/export")
    def export(format: Literal["json", "csv", "ndjson"] = "json", query: Query = Depends()):
        mime = {"json": "application/json", "csv": "text/csv", "ndjson": "application/x-ndjson"}[format]
        return Response(
            serialize(list(index.search(query)), format),
            media_type=mime,
            headers={"Content-Disposition": f'attachment; filename="pythia.{format}"'},
        )

    return routes


def register(server, index):
    @server.tool()
    def susceptibility_runs() -> dict:
        """List local Pythia runs, versions, provenance and coverage."""
        return {"runs": index.runs()}

    @server.tool()
    def susceptibility_search(query: Query) -> dict:
        """Search local token counts in one specific run and version."""
        return {"rows": list(index.search(query))}

    @server.tool()
    def susceptibility_cluster(run: str, version: str, cluster: int) -> dict:
        """Read all local observations for one contextual cluster."""
        return {"rows": index.detail(run, version, cluster)}

    @server.tool()
    def susceptibility_compare(run: str, version: str, left: int, right: int) -> dict:
        """Compare two contextual clusters in the same versioned run."""
        return {"clusters": index.compare(run, version, left, right)}

    @server.tool()
    def susceptibility_export(query: Query, format: str = "json") -> str:
        """Export local observations with provenance as csv, ndjson or json."""
        return serialize(list(index.search(query)), format)

    @server.tool()
    def susceptibility_experiments() -> dict:
        """Read validated mask results and untreated winding comparisons."""
        return index.experiments()


def cli(state):
    app = typer.Typer(no_args_is_help=True)

    def index():
        return Index(state["settings"].data_dir)

    @app.command()
    def import_example():
        typer.echo(index().ingest(EXAMPLE, SAMPLE))

    @app.command("import")
    def load(path: Path, metadata: Path | None = None):
        try:
            typer.echo(index().ingest(path, json.loads(metadata.read_text()) if metadata else None))
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc

    @app.command()
    def experiment(path: Path, grid: bool = False, config: Path | None = None):
        try:
            typer.echo(
                ingest_experiment(index(), path, grid, json.loads(config.read_text()) if config else None)
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc

    @app.command()
    def runs():
        typer.echo(json.dumps(index().runs(), ensure_ascii=False))

    @app.command()
    def experiments():
        typer.echo(json.dumps(index().experiments(), ensure_ascii=False))

    @app.command()
    def compare(run: str, version: str, left: int, right: int):
        typer.echo(json.dumps(index().compare(run, version, left, right), ensure_ascii=False))

    @app.command("export")
    @app.command("search")
    def search(
        run: str,
        version: str,
        q: str = "",
        mode: str = "word",
        case: bool = False,
        minimum: int = 1,
        format: str = "json",
    ):
        query = Query(run=run, version=version, q=q, mode=mode, case=case, minimum=minimum)
        typer.echo(serialize(list(index().search(query)), format), nl=False)

    return app
