from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from sklearn.decomposition import PCA
from sklearn.ensemble import IsolationForest
from sklearn.manifold import TSNE
from sklearn.preprocessing import StandardScaler

COLORES = {"carton": "#f9e2af", "papel": "#a6e3a1", "tela": "#89b4fa"}
COLOR_DEFECTO = "#cba6f7"
FEATS = ["brillo_medio", "contraste_rms", "varianza_laplaciano",
         "ruido_estimado", "colorido", "hist_entropia", "saturacion_media",
         "densidad_bordes", "gradiente_medio", "wb_ratio_rg", "wb_ratio_bg"]

CSS = """
:root{--bg:#11111b;--card:#181825;--line:#313244;--txt:#cdd6f4;--mut:#a6adc8;--acc:#89b4fa;--bad:#f38ba8}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font-family:Inter,'Segoe UI',sans-serif}
header{padding:28px 36px 8px}
h1{margin:0;font-size:26px;letter-spacing:-.5px}
header p{margin:4px 0 0;color:var(--mut);font-size:13px}
nav{position:sticky;top:0;z-index:9;background:rgba(17,17,27,.85);backdrop-filter:blur(8px);
    padding:10px 36px;border-bottom:1px solid var(--line);display:flex;gap:8px}
nav a{color:var(--mut);text-decoration:none;font-size:13px;padding:6px 14px;border-radius:20px;
      background:var(--card);border:1px solid var(--line);transition:.15s}
nav a:hover{color:#11111b;background:var(--acc)}
main{padding:20px 36px 48px}
h2{font-size:15px;font-weight:600;color:var(--acc);text-transform:uppercase;letter-spacing:1.5px;margin:34px 0 14px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px}
.kpi{background:linear-gradient(145deg,#1e1e2e,#181825);border:1px solid var(--line);border-radius:14px;padding:16px 18px}
.kpi small{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:1px}
.kpi b{display:block;font-size:28px;margin-top:6px}
.kpi span{font-size:11px;color:var(--mut)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:6px 10px;overflow:hidden}
.wide{grid-column:1/-1}
.gal{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px;padding:12px}
.it{background:#1e1e2e;border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:11px}
.it img{width:100%;height:130px;object-fit:cover;display:block}
.it div{padding:8px 10px;color:var(--mut)}
.it b{color:var(--bad)}
.tbl{width:100%;border-collapse:collapse;font-size:12px}
.tbl th{position:sticky;top:0;background:#313244;text-align:left;padding:8px 10px}
.tbl td{padding:6px 10px;border-bottom:1px solid var(--line)}
.tbl tr:hover td{background:#1e1e2e}
.scroll{max-height:420px;overflow:auto;padding:6px}
"""

@dataclass
class Contexto:
    df: pd.DataFrame
    X: np.ndarray
    Z: pd.DataFrame
    feats: list[str]
    raiz: Path
    reporte_json: Path | None = None

    def tiene(self, *cols: str) -> bool:
        return all(c in self.df.columns and self.df[c].notna().any() for c in cols)

class DetectorAnomalias:
    def __init__(self, contaminacion: float = 0.03, semilla: int = 42):
        self._c = contaminacion
        self._seed = semilla

    def aplicar(self, df: pd.DataFrame, X: np.ndarray) -> pd.DataFrame:
        salida = df.copy()
        if len(salida) < 10 or X.shape[1] == 0:
            salida["_anom"] = 0.0
            salida["anomalia"] = False
            return salida
        iso = IsolationForest(contamination=self._c, random_state=self._seed).fit(X)
        salida["_anom"] = -iso.score_samples(X)
        salida["anomalia"] = salida["_anom"] >= salida["_anom"].quantile(1 - self._c)
        return salida

def preparar_contexto(df: pd.DataFrame, raiz: Path, reporte_json: Path | None,
                    detector: DetectorAnomalias) -> Contexto:
    df = df.reset_index(drop=True)
    feats = [c for c in FEATS if c in df and df[c].notna().any()]
    if feats:
        X = StandardScaler().fit_transform(df[feats].fillna(df[feats].median()))
    else:
        X = np.zeros((len(df), 0))
    df = detector.aplicar(df, X)
    return Contexto(df, X, pd.DataFrame(X, columns=feats), feats,
                    Path(raiz), reporte_json)

def _fig_html(fig, titulo: str, alto: int = 360) -> str:
    fig.update_layout(
        template="plotly_dark", height=alto,
        title=dict(text=titulo, x=0.02, font=dict(size=14)),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=40, r=20, t=50, b=40), font=dict(color="#cdd6f4"),
        legend=dict(orientation="h", y=-0.2),
    )
    fig.update_xaxes(gridcolor="#313244")
    fig.update_yaxes(gridcolor="#313244")
    return fig.to_html(full_html=False, include_plotlyjs=False,
                       config={"displayModeBar": False, "responsive": True})

def _card(html: str, ancho: bool = False) -> str:
    return f'<div class="card{" wide" if ancho else ""}">{html}</div>'

def _kpi(label: str, valor, sub: str = "") -> str:
    return (f'<div class="kpi"><small>{label}</small>'
            f'<b>{valor}</b><span>{sub}</span></div>')

class Componente(ABC):
    @abstractmethod
    def render(self, ctx: Contexto) -> str | None: ...

class KpiImagenes(Componente):
    def render(self, ctx):
        return _kpi("Imágenes", len(ctx.df), f'{ctx.df["clase"].nunique()} clases')

class KpiAnomalias(Componente):
    def render(self, ctx):
        return _kpi("Anomalías", int(ctx.df["anomalia"].sum()), "IsolationForest 3%")

class KpiMedia(Componente):
    def __init__(self, col: str, etiqueta: str, sub: str, fmt: str = "{:.0f}"):
        self._col, self._et, self._sub, self._fmt = col, etiqueta, sub, fmt

    def render(self, ctx):
        if not ctx.tiene(self._col):
            return None
        return _kpi(self._et, self._fmt.format(ctx.df[self._col].mean()), self._sub)

class KpiExactitud(Componente):
    def render(self, ctx):
        if not ctx.reporte_json or not Path(ctx.reporte_json).exists():
            return None
        datos = json.loads(Path(ctx.reporte_json).read_text("utf-8"))
        acc = datos["metricas"]["exactitud_test"]
        return _kpi("Exactitud test", f"{acc * 100:.1f}%", "último entrenamiento")

class GraficoDona(Componente):
    def render(self, ctx):
        vc = ctx.df["clase"].value_counts()
        fig = go.Figure(go.Pie(
            labels=vc.index, values=vc.values, hole=.6,
            marker=dict(colors=[COLORES.get(c, COLOR_DEFECTO) for c in vc.index])))
        return _card(_fig_html(fig, "Distribución por clase"))

class GraficoHistograma(Componente):
    def __init__(self, col: str, log_x: bool = False):
        self._col, self._log = col, log_x

    def render(self, ctx):
        if not ctx.tiene(self._col):
            return None
        fig = px.histogram(ctx.df, x=self._col, color="clase", nbins=40,
                           barmode="overlay", opacity=.65,
                           color_discrete_map=COLORES, log_x=self._log)
        return _card(_fig_html(fig, f"Histograma · {self._col}"))

class GraficoDispersion(Componente):
    def __init__(self, x: str, y: str):
        self._x, self._y = x, y

    def render(self, ctx):
        if not ctx.tiene(self._x, self._y):
            return None
        fig = px.scatter(ctx.df, x=self._x, y=self._y, color="clase",
                         hover_data=["archivo"], color_discrete_map=COLORES,
                         opacity=.75)
        return _card(_fig_html(fig, f"Dispersión · {self._x} vs {self._y}"))

class GraficoCorrelacion(Componente):
    def render(self, ctx):
        if len(ctx.feats) < 3:
            return None
        fig = px.imshow(ctx.df[ctx.feats].corr(), color_continuous_scale="RdBu_r",
                        zmin=-1, zmax=1, text_auto=".2f", aspect="auto")
        return _card(_fig_html(fig, "Mapa de calor · correlación", 440), ancho=True)

class GraficoEmbedding(Componente):
    def __init__(self, maximo: int = 2000):
        self._max = maximo

    def render(self, ctx):
        if len(ctx.df) < 12 or len(ctx.feats) < 2:
            return None
        idx = ctx.df.sample(min(len(ctx.df), self._max), random_state=0).index
        emb = TSNE(2, init="pca", random_state=0,
                   perplexity=min(30, (len(idx) - 1) / 3)).fit_transform(ctx.X[idx])
        e = ctx.df.loc[idx, ["clase", "archivo", "anomalia"]].copy()
        e["x"], e["y"] = emb[:, 0], emb[:, 1]
        fig = px.scatter(e, x="x", y="y", color="clase", symbol="anomalia",
                         hover_data=["archivo"], color_discrete_map=COLORES,
                         symbol_map={False: "circle", True: "x"})
        return _card(_fig_html(fig, "Embedding t-SNE de características", 440),
                     ancho=True)

class GraficoSerieTemporal(Componente):
    def render(self, ctx):
        if not ctx.tiene("fecha_captura"):
            return None
        df = ctx.df.assign(
            fecha=pd.to_datetime(ctx.df["fecha_captura"], errors="coerce").dt.date)
        s = (df.dropna(subset=["fecha"]).groupby(["fecha", "clase"])
               .size().reset_index(name="n"))
        if s.empty:
            return None
        fig = px.bar(s, x="fecha", y="n", color="clase", color_discrete_map=COLORES)
        return _card(_fig_html(fig, "Serie temporal · imágenes por día"), ancho=True)

class GraficoViolin(Componente):
    def __init__(self, col: str):
        self._col = col

    def render(self, ctx):
        if not ctx.tiene(self._col):
            return None
        fig = px.violin(ctx.df, x="clase", y=self._col, color="clase", box=True,
                        points="outliers", color_discrete_map=COLORES)
        return _card(_fig_html(fig, f"Distribución (violín) · {self._col}"))

class GraficoMatrizDispersion(Componente):
    def render(self, ctx):
        cols = [c for c in ("brillo_medio", "contraste_rms", "varianza_laplaciano",
                            "colorido") if c in ctx.feats]
        if len(cols) < 3:
            return None
        fig = px.scatter_matrix(ctx.df, dimensions=cols, color="clase",
                                color_discrete_map=COLORES, opacity=.6)
        fig.update_traces(diagonal_visible=False, marker=dict(size=3))
        return _card(_fig_html(fig, "Matriz de dispersión", 560), ancho=True)

class HeatmapPerfilClase(Componente):
    def render(self, ctx):
        if len(ctx.feats) < 3:
            return None
        z = ctx.Z.assign(clase=ctx.df["clase"].values).groupby("clase").mean()
        fig = px.imshow(z, color_continuous_scale="RdBu_r", zmin=-2, zmax=2,
                        text_auto=".2f", aspect="auto")
        return _card(_fig_html(fig, "Mapa de calor · perfil por clase (z-score)", 360),
                     ancho=True)

class HeatmapSesiones(Componente):
    def render(self, ctx):
        if not ctx.tiene("sesion"):
            return None
        d = ctx.df.dropna(subset=["sesion"])
        top = d["sesion"].value_counts().head(20).index
        tabla = (d[d["sesion"].isin(top)]
                 .groupby(["clase", "sesion"]).size().unstack(fill_value=0))
        if tabla.empty:
            return None
        tabla.columns = [str(c)[-15:] for c in tabla.columns]
        fig = px.imshow(tabla, color_continuous_scale="Viridis", aspect="auto")
        return _card(_fig_html(fig, "Mapa de calor · imágenes por clase y sesión", 340),
                     ancho=True)

class GraficoPCA(Componente):
    def render(self, ctx):
        if len(ctx.df) < 5 or len(ctx.feats) < 3:
            return None
        p = PCA(2, random_state=0)
        emb = p.fit_transform(ctx.X)
        e = ctx.df[["clase", "archivo", "anomalia"]].copy()
        e["PC1"], e["PC2"] = emb[:, 0], emb[:, 1]
        var = p.explained_variance_ratio_.sum() * 100
        fig = px.scatter(e, x="PC1", y="PC2", color="clase", symbol="anomalia",
                         hover_data=["archivo"], color_discrete_map=COLORES,
                         symbol_map={False: "circle", True: "x"}, opacity=.7)
        return _card(_fig_html(fig, f"Embedding PCA ({var:.0f}% varianza)", 420))

class GraficoSerieMetrica(Componente):
    def __init__(self, col: str):
        self._col = col

    def render(self, ctx):
        if not ctx.tiene("fecha_captura", self._col):
            return None
        hora = ctx.df["hora_captura"].astype(str) if "hora_captura" in ctx.df \
            else "00:00:00"
        t = pd.to_datetime(ctx.df["fecha_captura"].astype(str) + " " + hora,
                           errors="coerce")
        d = ctx.df.assign(t=t).dropna(subset=["t"]).sort_values("t")
        if len(d) < 3:
            return None
        x = d["t"] if d["t"].nunique() >= 3 else list(range(len(d)))
        d["mm"] = d[self._col].rolling(max(3, len(d) // 30), min_periods=1).mean()
        fig = go.Figure()
        fig.add_trace(go.Scattergl(x=x, y=d[self._col], mode="markers", name="valor",
                                   marker=dict(size=4, color="#89b4fa", opacity=.35)))
        fig.add_trace(go.Scatter(x=x, y=d["mm"], mode="lines", name="media móvil",
                                 line=dict(color="#f9e2af", width=2)))
        return _card(_fig_html(fig, f"Serie temporal · {self._col}"))

class GraficoOutliersIQR(Componente):
    def render(self, ctx):
        datos = {}
        for c in ctx.feats:
            s = ctx.df[c].dropna()
            q1, q3 = s.quantile(.25), s.quantile(.75)
            i = q3 - q1
            datos[c] = int(((s < q1 - 1.5 * i) | (s > q3 + 1.5 * i)).sum())
        if not datos:
            return None
        s = pd.Series(datos).sort_values()
        fig = go.Figure(go.Bar(x=s.values, y=s.index, orientation="h",
                               marker=dict(color="#f38ba8")))
        return _card(_fig_html(fig, "Anomalías · outliers IQR por característica", 400))

class HistogramaAnomalia(Componente):
    def render(self, ctx):
        if not ctx.feats:
            return None
        fig = px.histogram(ctx.df, x="_anom", color="clase", nbins=40,
                           barmode="overlay", opacity=.65, color_discrete_map=COLORES)
        sel = ctx.df.loc[ctx.df["anomalia"], "_anom"]
        if len(sel):
            fig.add_vline(x=sel.min(), line_dash="dash", line_color="#f38ba8",
                          annotation_text="umbral")
        return _card(_fig_html(fig, "Puntaje de anomalía (IsolationForest)"))

class GraficoRadar(Componente):
    def render(self, ctx):
        if len(ctx.feats) < 3:
            return None
        m = ctx.df.groupby("clase")[ctx.feats].mean()
        m = (m - m.min()) / (m.max() - m.min() + 1e-9)
        fig = go.Figure()
        for c in m.index:
            fig.add_trace(go.Scatterpolar(
                r=list(m.loc[c]) + [m.loc[c].iloc[0]],
                theta=ctx.feats + [ctx.feats[0]], name=c, fill="toself",
                line=dict(color=COLORES.get(c, COLOR_DEFECTO)), opacity=.6))
        fig.update_layout(polar=dict(bgcolor="rgba(0,0,0,0)"))
        return _card(_fig_html(fig, "Perfil característico por clase", 440))

class GraficoCaja(Componente):
    def __init__(self, col: str):
        self._col = col

    def render(self, ctx):
        if not ctx.tiene(self._col):
            return None
        fig = px.box(ctx.df, x="clase", y=self._col, color="clase",
                     color_discrete_map=COLORES)
        return _card(_fig_html(fig, f"{self._col} por clase (outliers visibles)", 440))

class GaleriaAnomalias(Componente):
    def __init__(self, n: int = 12):
        self._n = n

    def render(self, ctx):
        if not ctx.feats:
            return None
        items = []
        for i, fila in ctx.df.nlargest(self._n, "_anom").iterrows():
            p = Path(fila["ruta"])
            p = p if p.is_absolute() else ctx.raiz / p
            if not p.exists():
                continue
            motivo = ctx.Z.loc[i].abs().idxmax()
            items.append(
                f'<div class="it"><img src="{p.as_uri()}"><div>{fila["clase"]} · '
                f'<b>{motivo}</b> z={ctx.Z.loc[i, motivo]:.1f}</div></div>')
        if not items:
            return None
        return ('<div class="card wide"><h3 style="margin:12px 14px 0;font-size:14px">'
                f'Imágenes más anómalas</h3><div class="gal">{"".join(items)}</div></div>')

class TablaAnomalias(Componente):
    def __init__(self, n: int = 15):
        self._n = n

    def render(self, ctx):
        if not ctx.feats:
            return None
        top = ctx.df.nlargest(self._n, "_anom").copy()
        top["motivo"] = [ctx.Z.loc[i].abs().idxmax() for i in top.index]
        top["z"] = [ctx.Z.loc[i, m] for i, m in zip(top.index, top["motivo"])]
        cols = [c for c in ("archivo", "clase", "motivo", "z", "_anom") if c in top]
        t = top[cols].rename(columns={"_anom": "score"}).to_html(
            index=False, classes="tbl", border=0, float_format=lambda v: f"{v:.2f}")
        return _card(f'<h3 style="margin:12px 14px 0;font-size:14px">'
                     f'Top anomalías (candidatas a revisar)</h3>'
                     f'<div class="scroll">{t}</div>', ancho=True)

class TablaOrganizada(Componente):
    def __init__(self, filas: int = 300):
        self._filas = filas

    def render(self, ctx):
        cols = [c for c in ("archivo", "clase", "sesion", "fuente", *ctx.feats[:5])
                if c in ctx.df]
        tabla = ctx.df[cols].head(self._filas).to_html(
            index=False, classes="tbl", border=0,
            float_format=lambda v: f"{v:.2f}")
        return _card(f'<div class="scroll">{tabla}</div>', ancho=True)

@dataclass
class Seccion:
    id: str
    titulo: str
    componentes: Sequence[Componente]

class EscritorDashboard(ABC):
    @abstractmethod
    def escribir(self, html: str, destino: Path) -> Path: ...

class EscritorHtmlLocal(EscritorDashboard):
    def escribir(self, html: str, destino: Path) -> Path:
        destino.mkdir(parents=True, exist_ok=True)
        js = destino / "plotly.min.js"
        if not js.exists():
            js.write_text(get_plotlyjs(), encoding="utf-8")
        salida = destino / "dashboard.html"
        salida.write_text(html, encoding="utf-8")
        return salida

class ConstructorDashboard:
    def __init__(self, kpis: Sequence[Componente], secciones: Sequence[Seccion],
                 escritor: EscritorDashboard,
                 detector: DetectorAnomalias | None = None,
                 log: Callable[[str], None] = print):
        self._kpis = kpis
        self._secciones = secciones
        self._escritor = escritor
        self._detector = detector or DetectorAnomalias()
        self._log = log

    def construir(self, df: pd.DataFrame, raiz: Path, destino: Path,
                  reporte_json: Path | None = None) -> Path:
        ctx = preparar_contexto(df, raiz, reporte_json, self._detector)
        html = self._pagina(ctx)
        return self._escritor.escribir(html, Path(destino))

    def _seguro(self, comp: Componente, ctx: Contexto) -> str | None:
        try:
            return comp.render(ctx)
        except Exception as e:
            self._log(f"[dashboard] {type(comp).__name__}: {e}")
            return None

    def _bloque(self, seccion: Seccion, ctx: Contexto) -> str:
        partes = [h for c in seccion.componentes if (h := self._seguro(c, ctx))]
        if not partes:
            return ""
        return (f'<h2 id="{seccion.id}">{seccion.titulo}</h2>'
                f'<div class="grid">{"".join(partes)}</div>')

    def _pagina(self, ctx: Contexto) -> str:
        kpis = "".join(h for c in self._kpis if (h := self._seguro(c, ctx)))
        nav = "".join(f'<a href="#{s.id}">{s.titulo}</a>' for s in self._secciones)
        cuerpo = "".join(self._bloque(s, ctx) for s in self._secciones)
        return f"""<!doctype html><html><head><meta charset="utf-8">
<script>(function(){{var o=CSSStyleSheet.prototype.insertRule;
CSSStyleSheet.prototype.insertRule=function(r,i){{try{{return o.call(this,r,i)}}catch(e){{return 0}}}}}})();</script>
<script src="plotly.min.js"></script><style>{CSS}</style></head><body>
<header><h1>Waste Vision · Dashboard</h1>
<p>Generado {datetime.now():%d/%m/%Y %H:%M} · análisis exploratorio del dataset</p></header>
<nav>{nav}</nav>
<main><div class="kpis">{kpis}</div>{cuerpo}</main></body></html>"""

def dashboard_por_defecto() -> ConstructorDashboard:
    kpis = [
        KpiImagenes(), KpiAnomalias(),
        KpiMedia("varianza_laplaciano", "Nitidez media", "var. Laplaciano"),
        KpiMedia("brillo_medio", "Brillo medio", "0–255"),
        KpiExactitud(),
    ]
    secciones = [
        Seccion("a", "4.1 Exploración", [
            GraficoDona(),
            GraficoHistograma("brillo_medio"),
            GraficoHistograma("varianza_laplaciano", log_x=True),
            GraficoHistograma("ruido_estimado"),
            GraficoHistograma("colorido"),
            GraficoViolin("contraste_rms"),
            GraficoDispersion("brillo_medio", "ruido_estimado"),
            GraficoDispersion("varianza_laplaciano", "densidad_bordes"),
            GraficoMatrizDispersion(),
            GraficoCorrelacion(),
            HeatmapPerfilClase(),
            HeatmapSesiones(),
            GraficoPCA(),
            GraficoEmbedding(),
            GraficoSerieTemporal(),
            GraficoSerieMetrica("brillo_medio"),
            GraficoSerieMetrica("varianza_laplaciano"),
        ]),
        Seccion("b", "4.2 Patrones y anomalías", [
            GraficoRadar(), GraficoCaja("colorido"),
            GraficoOutliersIQR(), HistogramaAnomalia(),
            GaleriaAnomalias(), TablaAnomalias(),
        ]),
        Seccion("c", "4.3 Datos organizados", [TablaOrganizada()]),
    ]
    return ConstructorDashboard(kpis, secciones, EscritorHtmlLocal())

def construir_dashboard(df: pd.DataFrame, raiz: Path, destino: Path,
                        reporte_json: Path | None = None) -> Path:
    return dashboard_por_defecto().construir(df, raiz, destino, reporte_json)

class GeneradorCorpus:
    COLUMNAS = ("archivo", "clase", "ruta", "sesion", "fuente", "licencia",
                "origen", "consentimiento")

    def __init__(self, version: str = "1.0.0"):
        self._version = version

    def generar(self, df: pd.DataFrame, destino: Path) -> Path:
        destino = Path(destino)
        destino.mkdir(parents=True, exist_ok=True)
        cols = [c for c in (*self.COLUMNAS, *FEATS) if c in df]
        df[cols].to_csv(destino / "corpus.csv", index=False, encoding="utf-8")
        manifest = self._manifest(df, cols)
        (destino / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), "utf-8")
        (destino / "DATA_CARD.md").write_text(self._ficha(df, manifest), "utf-8")
        return destino

    def _manifest(self, df: pd.DataFrame, cols: list[str]) -> dict:
        return {"version": self._version,
                "generado": datetime.now().isoformat(timespec="seconds"),
                "n_imagenes": len(df),
                "clases": df["clase"].value_counts().to_dict(),
                "columnas": cols}

    def _ficha(self, df: pd.DataFrame, manifest: dict) -> str:
        fuentes = df["fuente"].dropna().unique().tolist() if "fuente" in df else "—"
        stats = df[[c for c in FEATS if c in df]].describe().round(3).to_string()
        return (f"# Corpus de residuos v{self._version}\n\n"
                f"- Imágenes: {len(df)}\n- Clases: {manifest['clases']}\n"
                f"- Fuentes: {fuentes}\n\n## Estadísticos\n```\n{stats}\n```\n")

def generar_corpus(df: pd.DataFrame, destino: Path, version: str = "1.0.0") -> Path:
    return GeneradorCorpus(version).generar(df, destino)