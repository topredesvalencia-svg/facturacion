"""App Streamlit para generar facturas TopRedesValencia / SOSMADERA S.L.

Ejecutar:  streamlit run app.py
"""
import os
import tempfile
from datetime import date

import pandas as pd
import streamlit as st

import counters_store
import presupuesto_reader as pr
import hashlib
import facturas_core as fc

# Plantilla -> (serie de numeración, sufijo del nombre de descarga)
PLANTILLAS = {"topredes": "Top Redes", "sosmadera": "SOS Madera"}
SERIE_DE = {"topredes": "T", "sosmadera": "M"}
SUFIJO_DE = {"topredes": "TopRedes", "sosmadera": "SOSMadera"}


def nombre_descarga(numero, cliente, plantilla="topredes", sede="Valencia"):
    """Nombre de descarga según la plantilla.

    Top Redes : 26-T0006-CatherineAntequera-TopRedes
    SOS Madera: 26-M0040-JoseJoaquinPerezRedon-SOSMadera
    Sin tildes ni espacios.
    """
    import re
    import unicodedata
    sin_tildes = unicodedata.normalize("NFKD", cliente).encode("ascii", "ignore").decode("ascii")
    solo_letras = re.sub(r"[^A-Za-z0-9]", "", sin_tildes)
    sufijo = SUFIJO_DE[plantilla]
    if plantilla == "topredes" and sede == "Madrid":
        sufijo = "TopRedesMadrid"
    return f"{numero}-{solo_letras}-{sufijo}"


SALIDA = os.path.join(fc.HERE, "facturas_generadas")
os.makedirs(SALIDA, exist_ok=True)

st.set_page_config(page_title="Facturación Top Redes · SOS Madera", page_icon="🧾", layout="centered")

# Comprobación de versión: avisa si facturas_core.py en el repositorio no es el actualizado
VERSION_ESPERADA = "2026-12-04-importes"
if getattr(fc, "VERSION", None) != VERSION_ESPERADA:
    st.error(
        "⚠️ El archivo facturas_core.py del repositorio es una versión antigua. "
        "Sube TODOS los archivos de la carpeta (sobre todo facturas_core.py) y pulsa Reboot app. "
        "Hasta entonces, la sede Madrid y otras novedades no se aplicarán."
    )
st.markdown(
    "<h2 style='color:#E01B7D;margin-bottom:0'>Facturación</h2>"
    "<p style='color:#444;margin-top:2px'>Top Redes (serie T) · SOS Madera (serie M)</p>",
    unsafe_allow_html=True,
)

with st.expander("📌 Instrucciones importantes (leer antes de generar)", expanded=False):
    st.markdown(
        """
- **Plantilla:** *Top Redes* usa la serie **T**; *SOS Madera* usa la serie **M**. Se cambian a la vez.
- **Sede (Top Redes):** elige *Valencia* o *Madrid*. Cambia el título junto al logo y el nombre del fichero.
- **Número:** se propone el siguiente correlativo. Puedes escribir otro (si ya hay facturas emitidas fuera de la app). Al generar, el contador pasa al número usado + 1.
- **Precio incluye IVA:** márcalo si el importe es el **total con IVA** (la app lo desglosa). Si no lo marcas, el importe es la **base** y se le suma el IVA.
- **Tipo de IVA:** se propone según el NIF: *particular* → R (10 %), *empresa (CIF)* → N (21 %). Cámbialo a mano si hace falta.
- **Forma de pago:** elige *Transferencia* (añade los datos bancarios), *Tarjeta* o *Efectivo*.
- **Cuño PAGADA:** márcalo solo si la factura **ya está cobrada**. Si no, desmárcalo.
- **Descarga:** baja siempre el PDF y el Word. Los archivos no se guardan en el servidor.
        """
    )

# ------------------------------------------------------------ estado inicial
DEFAULTS = {
    "cliente": "", "nif": "", "linea1": "", "cp_ciudad": "",
    "lineas": [{"descripcion": "Instalación de red de seguridad para gatos", "cantidad": 1, "precio": 0.0}],
    "lineas_ver": 0, "incl_iva": True,
    "presu_ref": "", "presu_hash": None, "presu_info": None,
    "tipo_iva": "R", "forma_pago": "Transferencia", "pagada": True,
    "plantilla": "topredes", "fecha": date.today(), "pegado": "",
    "ultimo": None,
}
for k, v in DEFAULTS.items():
    st.session_state.setdefault(k, v)


def aplicar_pegado():
    """Callback: vuelca lo interpretado del texto pegado en el formulario."""
    datos = fc.parse_pegado(st.session_state.pegado)
    if "cliente" in datos: st.session_state.cliente = datos["cliente"]
    if "nif" in datos:
        st.session_state.nif = datos["nif"]
        st.session_state.tipo_iva = fc.tipo_iva_sugerido(datos["nif"])
    if "linea1" in datos: st.session_state.linea1 = datos["linea1"]
    if "cp_ciudad" in datos: st.session_state.cp_ciudad = datos["cp_ciudad"]
    if "descripcion" in datos or "precio" in datos:
        primera = dict(st.session_state.lineas[0]) if st.session_state.lineas else {"descripcion": "", "cantidad": 1, "precio": 0.0}
        if "descripcion" in datos: primera["descripcion"] = datos["descripcion"]
        if "precio" in datos:
            primera["precio"] = float(datos["precio"])
            st.session_state.incl_iva = bool(datos.get("precio_incluye_iva", True))
        st.session_state.lineas = [primera] + list(st.session_state.lineas[1:])
        st.session_state.lineas_ver += 1   # la tabla se vuelve a dibujar con los nuevos datos


def sugerir_iva():
    """Callback del NIF: propone el tipo de IVA según sea particular o empresa."""
    st.session_state.tipo_iva = fc.tipo_iva_sugerido(st.session_state.nif)


def nueva_factura():
    for k in ["cliente", "nif", "linea1", "cp_ciudad"]:
        st.session_state[k] = DEFAULTS[k]
    st.session_state.lineas = [{"descripcion": "", "cantidad": 1, "precio": 0.0}]
    st.session_state.lineas_ver += 1
    st.session_state.pegado = ""
    st.session_state.ultimo = None


# ------------------------------------------------------------ 1. pegar datos
with st.expander("📋 Pegar datos del cliente (rellena el formulario)", expanded=True):
    st.text_area(
        "Texto con los datos",
        key="pegado", height=140,
        placeholder="José Argimiro Pujol Espert\nC/ Arquitecto Segura de Lago, 7-1-14\n46014 Valencia\n25401056V\nImporte IVA incluido 120€ (desglosar)",
        label_visibility="collapsed",
    )
    st.button("Rellenar formulario", on_click=aplicar_pegado, use_container_width=True)

# ------------------------------------------------------------ 2. formulario
st.subheader("Datos de la factura")
col1, col2 = st.columns([1, 1])
with col1:
    plantilla = st.radio("Factura de", list(PLANTILLAS), key="plantilla", horizontal=True,
                         format_func=lambda k: PLANTILLAS[k],
                         help="Top Redes → serie T · SOS Madera → serie M")
with col2:
    fecha = st.date_input("Fecha", key="fecha", format="DD/MM/YYYY")
serie = SERIE_DE[plantilla]
sede = "Valencia"
if plantilla == "topredes":
    sede = st.radio("Sede", ["Valencia", "Madrid"], key="sede", horizontal=True,
                    help="Cambia el título junto al logo: Top Redes Valencia / Top Redes Madrid")
st.caption(f"Serie aplicada: **{serie}** ({PLANTILLAS[plantilla]}" + (f" · {sede})" if plantilla == "topredes" else ")"))

siguiente = counters_store.read_counters()[serie]
key_num = f"numero_{serie}"
if st.session_state.pop("_reset_numero", False):
    # se pide antes de dibujar el campo: es seguro reiniciarlo aquí
    st.session_state.pop(key_num, None)
if key_num not in st.session_state:
    st.session_state[key_num] = siguiente
st.number_input(
    f"Número de factura (serie {serie})", key=key_num, min_value=1, step=1,
    help=f"Por defecto, el siguiente correlativo ({fc.next_number(serie)}). Puedes cambiarlo si ya hay facturas emitidas fuera de la app.",
)
usado = int(st.session_state[key_num])
numero = f"26-{serie}{usado:04d}"
if usado < siguiente:
    st.warning(f"Este número es anterior al siguiente registrado ({fc.next_number(serie)}). Asegúrate de que no está ya emitido.")
elif usado > siguiente:
    st.info(f"Al generar, el siguiente número de la serie {serie} será 26-{serie}{usado + 1:04d}.")
st.caption(f"Numeración guardada en: {counters_store.backend_name()}")

st.text_input("Nombre / razón social", key="cliente")
c1, c2 = st.columns(2)
with c1:
    st.text_input("NIF / DNI / CIF", key="nif", on_change=sugerir_iva)
with c2:
    st.text_input("Ciudad / CP", key="cp_ciudad", placeholder="46014 Valencia")
st.text_input("Dirección", key="linea1", placeholder="C/ Arquitecto Segura de Lago, 7-1-14")
# ------------------------------------------------------------ 2b. presupuesto (opcional)
st.markdown("##### Presupuesto (opcional)")
st.caption("Sube el PDF del presupuesto SOS Madera: rellena las líneas, el IVA y el número de presupuesto.")
presu_file = st.file_uploader("Presupuesto en PDF", type=["pdf"], key="presu_file", label_visibility="collapsed")
if presu_file is not None:
    h = hashlib.md5(presu_file.getvalue()).hexdigest()
    if h != st.session_state.presu_hash:           # solo al subir un archivo nuevo
        try:
            info = pr.parse_presupuesto(presu_file.getvalue())
            st.session_state.presu_hash = h
            st.session_state.presu_info = info
            if info["referencia"]:
                st.session_state.presu_ref = info["referencia"]
            if info["lineas"]:
                st.session_state.lineas = [{"descripcion": l["descripcion"], "cantidad": 1,
                                            "precio": float(l["precio"])} for l in info["lineas"]]
                st.session_state.lineas_ver += 1
            st.session_state.incl_iva = False       # el presupuesto da la base; se suma IVA
            if info["iva_pct"] == 21:
                st.session_state.tipo_iva = "N"
            elif info["iva_pct"] == 10:
                st.session_state.tipo_iva = "R"
        except Exception as ex:  # noqa: BLE001
            st.error(f"No se pudo leer el presupuesto: {ex}")
    info = st.session_state.presu_info
    if info:
        for av in info["avisos"]:
            st.warning(av)
        pres_txt = {
            "Referencia": info["referencia"] or "—",
            "Cliente (presupuesto)": info["cliente"] or "—",
            "Base imponible": fc.fmt(info["base"]) if info["base"] is not None else "—",
            "IVA": (f"{info['iva_pct']} % · {fc.fmt(info['iva'])}" if info["iva"] is not None else "—"),
            "Total con IVA": fc.fmt(info["total"]) if info["total"] is not None else "—",
        }
        st.table(pres_txt)
st.text_input("Nº de presupuesto", key="presu_ref",
              help="Se imprime en cada línea de la factura. Se rellena solo al subir el PDF; también puedes escribirlo.")

st.markdown("##### Líneas de la factura")
st.caption("Pulsa **+** para añadir líneas. Cada línea muestra su importe; el total de la factura es la suma.")
df_lineas = pd.DataFrame(st.session_state.lineas)
editada = st.data_editor(
    df_lineas, key=f"ed_{st.session_state.lineas_ver}", num_rows="dynamic",
    hide_index=True, use_container_width=True,
    column_config={
        "descripcion": st.column_config.TextColumn("Descripción", width="large"),
        "cantidad": st.column_config.NumberColumn("Cant.", min_value=1, step=1, width="small"),
        "precio": st.column_config.NumberColumn("Precio (€)", step=1.0,
                                                format="%.2f", width="small"),
    },
)
# Se guardan TODAS las filas (también las vacías) para que la tabla no se reinicie al redibujar.
# Los importes negativos (líneas de abono) están permitidos.
lineas_ui = []
for _, fila in editada.iterrows():
    desc = "" if pd.isna(fila.get("descripcion")) else str(fila.get("descripcion")).strip()
    cant = 1 if pd.isna(fila.get("cantidad")) else int(fila.get("cantidad"))
    prec = 0.0 if pd.isna(fila.get("precio")) else float(fila.get("precio"))
    lineas_ui.append({"descripcion": desc, "cantidad": max(cant, 1), "precio": prec})
st.session_state.lineas = lineas_ui

c5, c6 = st.columns(2)
with c5:
    st.checkbox("El precio INCLUYE IVA (desglosar)", key="incl_iva",
                help="Marcado: el importe es el total con IVA. Sin marcar: el importe es la base y se suma IVA.")
    tipo = st.radio(
        "Tipo de IVA", ["R", "N"], key="tipo_iva", horizontal=True,
        format_func=lambda c: f"{c} · IVA {fc.IVA_CODES[c]} %",
        help="Se propone según el NIF: particular → 10 % · empresa (CIF) → 21 %. Puedes cambiarlo.",
    )
    st.caption("Propuesto: " + ("empresa → 21 %" if fc.es_empresa(st.session_state.nif) else "particular → 10 %"))
with c6:
    st.selectbox("Forma de pago", fc.PAYMENT_METHODS, key="forma_pago",
                 help="Transferencia añade los datos bancarios al pie de la factura")
    st.checkbox("Mostrar cuño PAGADA (factura cobrada)", key="pagada")

# ------------------------------------------------------------ 3. previsualización de importes
validas = [l for l in st.session_state.lineas if l["descripcion"] and l["precio"] != 0]
if validas:
    calc = fc.calcular_lineas(validas, tipo, st.session_state.incl_iva)
    st.markdown("##### Desglose")
    st.table({
        "Descripción": [l["descripcion"] for l in calc["lineas"]],
        "Cant.": [l["cantidad"] for l in calc["lineas"]],
        "Base línea": [fc.fmt(l["base"]) for l in calc["lineas"]],
        "IVA línea": [fc.fmt(l["iva"]) for l in calc["lineas"]],
        "Total línea": [fc.fmt(l["total"]) for l in calc["lineas"]],
    })
    st.markdown(
        f"**Total Bruto:** {fc.fmt(calc['base'])} · **IVA {calc['tipo_iva']} %:** {fc.fmt(calc['iva'])} "
        f"· **Total factura:** {fc.fmt(calc['total'])}"
    )
    info_c = st.session_state.presu_info
    if info_c and info_c.get("total") is not None:
        from decimal import Decimal
        total_presu = Decimal(str(info_c["total"]))
        dif = abs(Decimal(str(calc["total"])) - total_presu)
        if dif > Decimal("0.01"):
            st.warning(f"El total de la factura ({fc.fmt(calc['total'])}) no coincide con el del presupuesto ({fc.fmt(float(total_presu))}).")
        else:
            st.success("Los totales coinciden con el presupuesto.")

# ------------------------------------------------------------ 4. generar
errores = []
if not st.session_state.cliente.strip(): errores.append("Falta el nombre del cliente")
if not st.session_state.nif.strip(): errores.append("Falta el NIF")
if not st.session_state.linea1.strip(): errores.append("Falta la dirección")
if not st.session_state.cp_ciudad.strip(): errores.append("Falta el CP y la ciudad")
if not validas: errores.append("Añade al menos una línea con descripción y precio distinto de 0")
for e in errores:
    st.warning(e)

if st.button("⬇️ Generar factura", type="primary", disabled=bool(errores), use_container_width=True):
    direccion = " - ".join(x for x in [st.session_state.linea1.strip(), st.session_state.cp_ciudad.strip()] if x)
    datos = {
        "cliente": st.session_state.cliente.strip(),
        "nif": st.session_state.nif.strip().upper(),
        "direccion": direccion,
        "numero": numero,
        "fecha": fecha.strftime("%d/%m/%Y"),
        "forma_pago": st.session_state.forma_pago,
        "pagada": st.session_state.pagada,
        "lineas": [
            {**l, "descripcion": (f"Presupuesto {st.session_state.presu_ref.strip()}\n" if st.session_state.presu_ref.strip() else "") + l["descripcion"]}
            for l in validas
        ],
        "descripcion_lineas": [],
        "cantidad": 1,
        "precio": 0.0,
        "precio_incluye_iva": st.session_state.incl_iva,
        "iva_code": tipo,
        "plantilla": plantilla,
        "sede": sede,
    }
    try:
        with st.spinner("Generando PDF..."):
            docx_path, pdf_path, imp = fc.build_invoice(datos, SALIDA)
        fc.commit_number(serie, usado)   # solo se avanza si todo ha ido bien
        st.session_state["_reset_numero"] = True  # al siguiente rerun, el campo vuelve a proponer el nuevo número
        st.session_state["_gen_ok"] = True
        st.session_state.ultimo = {"numero": numero, "pdf": pdf_path, "docx": docx_path,
                                   "total": fc.fmt(imp["total"]),
                                   "nombre": nombre_descarga(numero, datos["cliente"], plantilla, sede)}
    except Exception as ex:  # noqa: BLE001
        st.error(
            f"No se pudo completar la factura: {ex}\n\n"
            "Si el error menciona funciones o argumentos, sube TODOS los archivos de esta carpeta "
            "al repositorio (app.py, facturas_core.py, counters_store.py), no solo app.py."
        )

if st.session_state.pop("_gen_ok", False):
    st.rerun()   # fuera del try: refresca el campo de número con el nuevo correlativo

# ------------------------------------------------------------ 5. descargas
ult = st.session_state.ultimo
if ult:
    st.success(f"✅ Factura **{ult['numero']}** generada · Total {ult['total']}")
    d1, d2 = st.columns(2)
    with d1:
        with open(ult["pdf"], "rb") as f:
            st.download_button("📄 Descargar PDF", f, file_name=ult["nombre"] + ".pdf",
                               mime="application/pdf", use_container_width=True)
    with d2:
        with open(ult["docx"], "rb") as f:
            st.download_button("📝 Descargar Word (editable)", f, file_name=ult["nombre"] + ".docx",
                               mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               use_container_width=True)
    st.button("➕ Nueva factura", on_click=nueva_factura)
