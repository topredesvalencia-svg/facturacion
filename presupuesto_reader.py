"""Lector de presupuestos SOS Madera (PDF) para rellenar la factura.

Extrae: referencia, cliente, partidas (con su precio o agrupadas por precio
conjunto), base imponible, % IVA, importe de IVA y total con IVA.
Usa pypdf (librería Python, sin programas del sistema).
"""
import io
import re

from pypdf import PdfReader

_AMOUNT = r"-?\d{1,3}(?:\.\d{3})*,\d{2}"


def _num(txt):
    """'1.576,00' -> 1576.00 (float)."""
    return float(txt.replace(".", "").replace(",", "."))


def _last_amount(line):
    m = re.findall(_AMOUNT, line)
    return _num(m[-1]) if m else None


def extraer_texto(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def parse_presupuesto(data: bytes) -> dict:
    return parse_texto(extraer_texto(data))


def parse_texto(texto: str) -> dict:
    """Devuelve dict con referencia, cliente, lineas, base, iva_pct, iva, total.

    lineas: [{"descripcion": str, "precio": float}] — el precio es el de la
    partida, o el precio conjunto del grupo de partidas que no tienen precio
    propio (en ese caso la descripción recoge todas esas partidas).
    """
    lineas_txt = [l.strip() for l in texto.splitlines()]
    out = {"referencia": "", "cliente": "", "lineas": [],
           "base": None, "iva_pct": None, "iva": None, "total": None, "avisos": []}

    for l in lineas_txt:
        m = re.match(r"Referencia\s+(SOS-\d{4}/[A-Za-z0-9\-]+)", l)
        if m and not out["referencia"]:
            out["referencia"] = m.group(1)
        m = re.match(r"Cliente\s+(.+)$", l)
        if m and not out["cliente"]:
            out["cliente"] = m.group(1).strip()
        if l.startswith("Base imponible") and out["base"] is None:
            out["base"] = _last_amount(l)
        m = re.match(r"IVA\s+(\d{1,2})\s*%\s+(" + _AMOUNT + ")", l)
        if m and out["iva"] is None:
            out["iva_pct"] = int(m.group(1))
            out["iva"] = _num(m.group(2))
        if l.startswith("TOTAL PRESUPUESTO") and out["total"] is None:
            out["total"] = _last_amount(l)

    # ---- partidas: entre "5. Presupuesto" y "Base imponible"
    try:
        ini = next(i for i, l in enumerate(lineas_txt) if l.startswith("5. Presupuesto"))
    except StopIteration:
        ini = None
    if ini is not None:
        fin = next((i for i in range(ini, len(lineas_txt))
                    if lineas_txt[i].startswith("Base imponible")), len(lineas_txt))
        bloque = [l for l in lineas_txt[ini + 1:fin] if l]
        partidas = []     # {"num", "titulo", "precio", "rango"}
        conjuntos = []    # {"desde", "hasta", "precio"}
        actual = None
        rango_pendiente = None
        for l in bloque:
            if re.fullmatch(r"\d{2}", l):
                actual = {"num": l, "titulo": "", "precio": None}
                partidas.append(actual)
                continue
            m = re.search(r"partidas\s+(\d{2})\s+a\s+(\d{2})", l)
            if m and l.lower().startswith("partidas"):
                rango_pendiente = (m.group(1), m.group(2))
                continue
            if re.fullmatch(_AMOUNT + r"\s*€?", l):
                precio = _num(re.sub(r"[€\s]", "", l))
                if rango_pendiente:           # precio conjunto de un rango
                    conjuntos.append({"desde": rango_pendiente[0],
                                      "hasta": rango_pendiente[1], "precio": precio})
                    rango_pendiente = None
                elif actual is not None and actual["precio"] is None:
                    actual["precio"] = precio  # precio propio de la partida
                continue
            if actual is not None and not actual["titulo"] and not l.startswith("Precio conjunto"):
                actual["titulo"] = l

        def _linea(grupo, precio):
            desc = "\n".join(f"{g['num']}. {g['titulo']}" for g in grupo)
            if len(grupo) > 1:
                desc = f"Partidas {grupo[0]['num']} a {grupo[-1]['num']}\n" + desc
            return {"descripcion": desc, "precio": precio}

        por_num = {p["num"]: p for p in partidas}
        usados = set()
        for c in conjuntos:                   # precios conjuntos (un solo importe)
            grupo = [p for p in partidas if c["desde"] <= p["num"] <= c["hasta"]]
            usados.update(p["num"] for p in grupo)
            if grupo:
                out["lineas"].append(_linea(grupo, c["precio"]))
        for p in partidas:                    # partidas con precio propio
            if p["num"] in usados:
                continue
            if p["precio"] is not None:
                out["lineas"].append(_linea([p], p["precio"]))
                usados.add(p["num"])
        sin_precio = [p for p in partidas if p["num"] not in usados]
        if sin_precio:
            out["lineas"].append(_linea(sin_precio, 0.0))
            out["avisos"].append("Hay partidas sin precio; indica el importe en la tabla.")
    if not out["lineas"]:
        out["avisos"].append("No se han encontrado partidas en el PDF.")
    if not out["referencia"]:
        out["avisos"].append("No se ha encontrado la referencia SOS-AAAA/XXX.")

    # comprobación: la suma de partidas debe coincidir con la base
    suma = round(sum(l["precio"] for l in out["lineas"]), 2)
    if out["base"] is not None and abs(suma - out["base"]) > 0.01:
        out["avisos"].append(f"La suma de partidas ({suma:.2f} €) no coincide con la base ({out['base']:.2f} €).")
    return out
