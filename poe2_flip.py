#!/usr/bin/env python3
"""Ciclos de flip no Currency Exchange do PoE 2 (histórico oficial da GGG).

Uso: python poe2_flip.py [--hours 8] [--min-volume 20] [--top 20]
Só biblioteca padrão. Os dados são de horas já fechadas, não do livro de ordens atual.
"""
import argparse, functools, html, json, os, statistics, time, urllib.error, urllib.request
from collections import defaultdict

URL = "https://web.poecdn.com/api/currency-exchange/poe2/{}"
P = "Metadata/Items/Currency/"
HUBS = {P + "CurrencyModValues": "Divine",
        P + "CurrencyAddModToRare": "Exalted",
        P + "CurrencyRerollRare": "Chaos"}


NAMES_URL = "https://repoe-fork.github.io/poe2/base_items.min.json"


@functools.lru_cache(maxsize=None)
def item_names():
    """ID interno -> nome em inglês (dados extraídos do jogo pelo RePoE)."""
    try:
        req = urllib.request.Request(NAMES_URL, headers={"User-Agent": "poe2-flip/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return {k: v["name"] for k, v in json.load(r).items() if v.get("name")}
    except (OSError, ValueError) as e:
        print(f"Nomes indisponíveis, usando IDs: {e}")
        return {}


def name(i):
    return HUBS.get(i) or item_names().get(i) or i.rsplit("/", 1)[-1]


def fetch(ts):
    req = urllib.request.Request(URL.format(ts), headers={"User-Agent": "poe2-flip/1.0 (uso pessoal)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r).get("markets", [])


def rates(markets, league):
    """(a, b) -> (preço de 1 b medido em a, volume em a), pela média negociada."""
    out = {}
    for m in markets:
        if m.get("league") != league:
            continue
        a, b = m["market_pair"]
        vol = m.get("volume_traded", {})
        va, vb = vol.get(a, 0), vol.get(b, 0)
        if va and vb:
            out[a, b] = (va / vb, va)
            out[b, a] = (vb / va, vb)
    return out


def cycles(r, min_volume):
    """A -> X -> B -> A. Retorna {(A, X, B): (retorno, gargalo de volume em A)}."""
    found = {}
    items = {x for _, x in r}
    for a in HUBS:
        for b in HUBS:
            if a == b or (a, b) not in r:
                continue
            for x in items - {a, b}:
                if (a, x) not in r or (b, x) not in r:
                    continue
                buy, vol_buy = r[a, x]
                sell, vol_sell = r[b, x]
                back, vol_back = r[a, b]
                liquidity = min(vol_buy, vol_sell * back, vol_back)
                if liquidity >= min_volume * r.get((a, P + "CurrencyAddModToRare"), (1, 0))[0]:
                    found[a, x, b] = (sell * back / buy - 1, liquidity)
    return found


PAGE = """<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PoE 2 Flip</title>
<style>:root{color-scheme:light dark}body{font:16px system-ui;margin:0 auto;padding:16px;max-width:600px}
input{font:inherit;width:100%%;box-sizing:border-box;padding:10px}
.c{border:1px solid #8886;border-radius:10px;padding:12px;margin:10px 0}
b{font-size:1.4em;color:#2a9d4b}small{opacity:.7;display:block}</style>
<h2>PoE 2 Flip</h2>
<div class="c">%s</div>
%s
<small>%s · %dh analisadas · atualizado <span id="t" data-t="%d"></span><br>Retorno antes da taxa em Gold. Confira no jogo.</small>
<p><input placeholder="Filtrar item ou moeda" oninput="for(const c of document.querySelectorAll('.c'))c.hidden=!c.textContent.toLowerCase().includes(this.value.toLowerCase())"></p>
%s
<script>t.textContent=new Date(t.dataset.t*1000).toLocaleString('pt-BR')</script></html>"""


def divine_quote(markets, league):
    """(média, mínimo, máximo) em Exalted por 1 Divine numa hora, ou None."""
    divine, exalted = list(HUBS)[:2]
    for m in markets:
        if m.get("league") != league or set(m["market_pair"]) != {divine, exalted}:
            continue
        def ratio(d):
            return d[exalted] / d[divine] if d and d.get(divine) and d.get(exalted) else None
        avg = ratio(m.get("volume_traded"))
        if not avg:
            return None
        ends = [x for x in (ratio(m.get("lowest_ratio")), ratio(m.get("highest_ratio"))) if x]
        return avg, min(ends, default=avg), max(ends, default=avg)
    return None


def quote_text(series):
    if not series:
        return "Cotação Divine/Exalted indisponível"
    _, avg, low, high = series[0]
    return (f"1 Divine = {avg:.1f} Exalted (média negociada)\n"
            f"Faixa da última hora: {low:.1f} a {high:.1f} Exalted por Divine")


def chart(series):
    """Gráfico SVG da média; series vem da hora mais nova para a mais antiga."""
    if len(series) < 2:
        return ""
    values = [q[1] for q in series]
    low, high = min(values), max(values)
    first, span = series[-1][0], series[0][0] - series[-1][0]
    points = " ".join(
        f"{(q[0] - first) / span * 300:.1f},{110 - (q[1] - low) / ((high - low) or 1) * 100:.1f}"
        for q in reversed(series))
    return (f'<div class="c">Divine em Exalted, últimas {span // 3600 + 1}h'
            f'<small>máx. {high:.1f}</small>'
            f'<svg viewBox="0 0 300 120" width="100%" role="img" aria-label="Preço da Divine">'
            f'<polyline points="{points}" fill="none" stroke="#2a9d4b" stroke-width="2"/></svg>'
            f'<small>mín. {low:.1f} · agora {values[0]:.1f}</small></div>')


def write_html(path, league, used, rows, quote):
    cards = "".join(
        f'<div class="c"><b>{roi:.1%}</b><div>{html.escape(" → ".join(map(name, (a, x, b, a))))}</div>'
        f"<small>Lucro em {wins}/{used}h · volume {liq:.0f} {name(a)}/h</small></div>"
        for _, roi, wins, liq, a, x, b in rows) or "<p>Nenhum ciclo consistente agora.</p>"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(PAGE % (quote_text(quote).replace("\n", "<br>"), chart(quote), html.escape(league), used, time.time(), cards))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--league", default="Conquerors of Wraeclast")
    ap.add_argument("--hours", type=int, default=8)
    ap.add_argument("--chart-hours", type=int, default=48)
    ap.add_argument("--min-volume", type=float, default=20, help="volume mínimo por hora, em Exalted")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--html", help="gera uma página para celular neste caminho")
    args = ap.parse_args()

    last = int(time.time()) // 3600 * 3600 - 3600
    history, leagues, used = defaultdict(list), set(), 0
    series = []
    for n in range(max(args.hours, args.chart_hours)):
        ts = last - 3600 * n
        try:
            markets = fetch(ts)
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"Hora {ts} ignorada: {e}")
            continue
        leagues |= {m.get("league") for m in markets}
        r = rates(markets, args.league)
        point = divine_quote(markets, args.league)
        if point and n < args.chart_hours:
            series.append((ts, *point))
        if r and n < args.hours:
            used += 1
            for key, value in cycles(r, args.min_volume).items():
                history[key].append(value)
        time.sleep(1)

    if not used:
        raise SystemExit(f"Sem dados para '{args.league}'. Ligas encontradas: {sorted(filter(None, leagues))}")

    rows = []
    for (a, x, b), values in history.items():
        roi = statistics.median(v[0] for v in values)
        wins = sum(v[0] > 0 for v in values)
        # exige lucro mediano e presença consistente
        if roi > 0.02 and wins >= max(2, used * 0.6):
            rows.append((roi * wins / used, roi, wins, statistics.median(v[1] for v in values), a, x, b))

    if args.html:
        write_html(args.html, args.league, used, sorted(rows, reverse=True)[:args.top], series)

    print("\n" + quote_text(series))
    print(f"\n{args.league} | {used}h analisadas | retorno ANTES da taxa em Gold\n")
    print(f"{'ROI':>7} {'Horas+':>7} {'Vol/h':>10}  Ciclo")
    for _, roi, wins, liq, a, x, b in sorted(rows, reverse=True)[:args.top]:
        print(f"{roi:7.1%} {wins:>3}/{used:<3} {liq:>10.1f}  {name(a)} -> {name(x)} -> {name(b)} -> {name(a)}  (vol em {name(a)})")
    if not rows:
        print("Nenhum ciclo consistente. Tente --min-volume menor ou --hours diferente.")


if __name__ == "__main__":
    main()
