from datetime import datetime
import json
import re
from urllib.parse import urljoin
from playwright.sync_api import sync_playwright

URL_ORIGEN = "https://www.daltonseminuevos.com.mx/cdmx/copilco"
ARCHIVO_SALIDA = "inventario.json"


def limpiar_texto(texto):
  return re.sub(r"\s+", " ", (texto or "")).strip()


def extraer_km(texto):
  if not texto:
    return 0
  match = re.search(
      r"([\d,]+)\s*(?:km\b|kms\b|kil[oó]metros?\b)", texto, re.IGNORECASE
  )
  if match:
    limpio = match.group(1).replace(",", "")
    if limpio.isdigit():
      return int(limpio)
  return 0


def extraer_precio(texto, km=0):
  if not texto:
    return 0
  # Prioridad 1: montos explícitos con signo de pesos ($)
  pesos = re.findall(r"\$\s*([\d,]+(?:\.\d{1,2})?)", texto)
  for raw in pesos:
    limpio = raw.replace(",", "").split(".")[0]
    if limpio.isdigit():
      valor = int(limpio)
      if 60000 <= valor <= 5000000 and valor != km:
        return valor

  # Prioridad 2: números seguidos de MXN / pesos que NO tengan "km" pegado
  sin_km = re.sub(
      r"[\d,]+\s*(?:km\b|kms\b|kil[oó]metros?\b)", " ", texto, flags=re.IGNORECASE
  )
  moneda = re.findall(
      r"([\d,]+)\s*(?:mxn|pesos|mn)\b", sin_km, flags=re.IGNORECASE
  )
  for raw in moneda:
    limpio = raw.replace(",", "")
    if limpio.isdigit():
      valor = int(limpio)
      if 60000 <= valor <= 5000000 and valor != km:
        return valor

  return 0


def extraer_anio(texto):
  if not texto:
    return 0
  coincidencias = re.findall(r"\b(199\d|20[0-2]\d)\b", texto)
  for a in coincidencias:
    anio = int(a)
    if 1995 <= anio <= 2027:
      return anio
  return 0


def es_imagen_valida(url):
  if not url:
    return False
  u = url.lower()
  if u.startswith("data:image/svg") or ".svg" in u:
    return False
  bloqueadas = [
      "logo",
      "brand",
      "icon",
      "sprite",
      "avatar",
      "placeholder",
      "loading",
      "spinner",
      "banner",
      "whatsapp",
      "facebook",
      "instagram",
      "dalton-logo",
  ]
  if any(b in u for b in bloqueadas):
    return False
  return True


def es_vehiculo_valido(titulo, anio, precio, km, fotos):
  t = (titulo or "").strip().lower()
  if not t or len(t) < 4:
    return False

  patrones_ruido = [
      "seminuevos de ",
      "autos de ",
      "vehículos de ",
      "vehiculos de ",
      "rango de precio",
      "desde $",
      "hasta $",
      " a $",
      "ver todos",
      "cotizar",
      "crédito",
      "credito",
  ]
  if any(p in t for p in patrones_ruido):
    return False

  if not fotos or len(fotos) == 0:
    return False
  if anio == 0:
    return False
  if precio <= 0:
    return False
  # Evita que un número idéntico al kilometraje se cuele como precio
  if km > 0 and precio == km:
    return False

  return True


def obtener_inventario():
  fecha_hoy = datetime.now().strftime("%d/%m/%Y")
  vehiculos = []
  ids_vistos = set()

  with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    )
    page = context.new_page()
    page.goto(URL_ORIGEN, wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(3000)

    for _ in range(8):
      page.evaluate("window.scrollBy(0, document.body.scrollHeight / 6)")
      page.wait_for_timeout(700)

    candidatos = page.evaluate("""
            () => {
                const selectores = [
                    'article',
                    '.card',
                    '.vehicle-card',
                    '.car-card',
                    '.product-card',
                    '[class*="vehicle"]',
                    '[class*="seminuevo"]',
                    '[class*="auto"]',
                    '[class*="card"]'
                ];
                const encontrados = [];
                const vistos = new Set();

                for (const sel of selectores) {
                    const nodos = document.querySelectorAll(sel);
                    for (const el of nodos) {
                        if (vistos.has(el)) continue;
                        const texto = (el.innerText || '').trim();
                        const imgs = Array.from(el.querySelectorAll('img'))
                            .map(img => {
                                const w = img.naturalWidth || img.width || 0;
                                const h = img.naturalHeight || img.height || 0;
                                const src = img.getAttribute('src') || img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || '';
                                return { src, w, h };
                            })
                            .filter(item => item.src && !item.src.startsWith('data:image/svg') && (item.w === 0 || item.w >= 140) && (item.h === 0 || item.h >= 90));
                        const enlace = el.querySelector('a[href]');
                        const href = enlace ? enlace.getAttribute('href') : '';

                        if (texto.length > 15 && imgs.length > 0) {
                            vistos.add(el);
                            encontrados.push({
                                texto: texto,
                                fotos: imgs.map(i => i.src),
                                href: href
                            });
                        }
                    }
                }
                return encontrados;
            }
        """)

    browser.close()

  for idx, item in enumerate(candidatos, start=1):
    texto_completo = limpiar_texto(item.get("texto", ""))
    lineas = [
        limpiar_texto(l) for l in (item.get("texto", "") or "").splitlines()
    ]
    lineas = [l for l in lineas if l]

    titulo = ""
    for l in lineas:
      l_low = l.lower()
      if l.startswith("$"):
        continue
      if "km" in l_low and not re.search(
          r"\b(199\d|20[0-2]\d)\b", l_low
      ):
        continue
      if any(k in l_low for k in ["seminuevos de ", "autos de ", "a $"]):
        continue
      if len(l) >= 5:
        titulo = l
        break

    if not titulo and lineas:
      titulo = lineas[0]

    anio = extraer_anio(texto_completo)
    km = extraer_km(texto_completo)
    precio = extraer_precio(texto_completo, km=km)

    fotos_limpias = []
    for f in item.get("fotos", []):
      url_f = urljoin(URL_ORIGEN, f.strip())
      if es_imagen_valida(url_f) and url_f not in fotos_limpias:
        fotos_limpias.append(url_f)

    if not es_vehiculo_valido(titulo, anio, precio, km, fotos_limpias):
      continue

    href = item.get("href", "")
    id_match = re.search(r"(\d{4,})", href)
    vehiculo_id = id_match.group(1) if id_match else f"copilco-{idx}"

    if vehiculo_id in ids_vistos:
      vehiculo_id = f"{vehiculo_id}-{idx}"
    ids_vistos.add(vehiculo_id)

    vehiculos.append({
        "id": str(vehiculo_id),
        "titulo": titulo,
        "anio": anio,
        "precio": precio,
        "km": km,
        "fotos": fotos_limpias,
        "ficha": {
            "duenos": "Consultar",
            "llaves": "Consultar",
            "manuales": "Consultar",
            "tenencias_o_doc": "Consultar",
        },
        "actualizado": fecha_hoy,
    })

  return vehiculos


def main():
  datos = obtener_inventario()
  with open(ARCHIVO_SALIDA, "w", encoding="utf-8") as f:
    json.dump(datos, f, ensure_ascii=False, indent=2)
  print(f"Inventario guardado con {len(datos)} unidades reales.")


if __name__ == "__main__":
  main()
