"""Funções de cálculo do app do TAF (repositório taf-cbmpe), copiadas SEM alteração em 25/12/2026,
para o app de estudos calcular exatamente igual. Se mudar uma regra no app do TAF, mude aqui também."""
import datetime
import re
import unicodedata
import pandas as pd

TIPOS_EXERCICIO = ["forca", "isometria", "corrida", "tempo", "cronometrado", "distancia"]

TIPOS_EXERCICIO_DESC = {
    "forca": "séries x repetições",
    "isometria": "sustentação em segundos por série (prancha, barra isométrica)",
    "corrida": "distância + tempo",
    "tempo": "duração livre (aquecimento, caminhada, mobilidade)",
    "cronometrado": "tempo cronometrado (ex.: shuttle run, isometria)",
    "distancia": "distância/marca em metros (ex.: salto)",
}

NOME_EDITAL_2026 = "CBMPE 2026"

PERIODO_TAF = {NOME_EDITAL_2026: {"inicio": "2027-07-23", "fim": "2027-08-01"}}

PROVAS_CBMPE_2026 = [
    {
        "id": "barra_dinamica", "nome": "Barra fixa – flexão e extensão (dinâmico)", "sexo": "M",
        "tipo_medida": "repeticoes", "melhor": "maior", "meta_masc": 8, "meta_fem": None,
        "dia_prova": 1, "tentativas": 1, "natacao": False,
        "observacao": "Pegada pronada, queixo acima da barra, extensão total dos cotovelos. Proibido kipping/balanço, "
                      "parar para descansar ou usar luva/magnésio (item 14.9).",
    },
    {
        "id": "barra_isometria", "nome": "Barra fixa – suspensão em isometria (estático)", "sexo": "F",
        "tipo_medida": "tempo", "melhor": "maior", "meta_masc": None, "meta_fem": 22,
        "dia_prova": 1, "tentativas": 1, "natacao": False,
        "observacao": "Queixo acima da barra sem apoiar, corpo retesado (item 14.10).",
    },
    {
        "id": "natacao_100m", "nome": "Natação 100 m", "sexo": "ambos",
        "tipo_medida": "tempo", "melhor": "menor", "meta_masc": 110, "meta_fem": 120,
        "dia_prova": 1, "tentativas": 1, "natacao": True,
        "observacao": "Qualquer estilo; não pode parar, apoiar na borda/raia nem tocar o fundo (item 14.15).",
    },
    {
        "id": "flexao_abdominal", "nome": "Flexão abdominal em 1 minuto", "sexo": "ambos",
        "tipo_medida": "repeticoes", "melhor": "maior", "meta_masc": 45, "meta_fem": 40,
        "dia_prova": 2, "tentativas": 1, "natacao": False,
        "observacao": "NÃO é o abdominal remador. Deitado de costas, joelhos a ~45º, pés paralelos (abertura do quadril) e "
                      "pés/joelhos SEGUROS por um avaliador; antebraços cruzados no peito com as mãos nos ombros o tempo todo. "
                      "Sobe até os cotovelos tocarem a coxa (entre o meio da coxa e o joelho) e desce até a parte inferior das "
                      "escápulas tocar o solo. Pausas permitidas dentro do 1 minuto; 1 tentativa (item 14.11).",
    },
    {
        "id": "salto_horizontal", "nome": "Salto horizontal (parado)", "sexo": "ambos",
        "tipo_medida": "distancia", "melhor": "maior", "meta_masc": 1.70, "meta_fem": 1.30,
        "dia_prova": 2, "tentativas": 2, "natacao": False,
        "observacao": "Pés paralelos atrás da linha, saída simultânea dos pés; vale a marca mais próxima da linha. "
                      "2 tentativas com 5 min de intervalo (item 14.12).",
    },
    {
        "id": "shuttle_run", "nome": "Shuttle run", "sexo": "ambos",
        "tipo_medida": "tempo", "melhor": "menor", "meta_masc": 11.40, "meta_fem": 13.40,
        "dia_prova": 2, "tentativas": 2, "natacao": False,
        "observacao": "Blocos a 9,14 m; colocar (não jogar) o bloco além da linha. 2 tentativas (item 14.13).",
    },
    {
        "id": "corrida_2400m", "nome": "Corrida de 2.400 m", "sexo": "ambos",
        "tipo_medida": "tempo", "melhor": "menor", "meta_masc": 756, "meta_fem": 889,
        "dia_prova": 2, "tentativas": 1, "natacao": False,
        "observacao": "Pode caminhar, mas NÃO pode parar nem sair da pista — parar reprova (item 14.14).",
    },
]

DESCRICAO_TAF_2026 = (
    "Edital de Abertura 002/2026 (CBMPE, Instituto AOCP), item 14. Exames de Aptidão Física eliminatórios "
    "para TODOS os cargos, em 2 dias consecutivos. Dia 1: barra fixa e natação. Dia 2: flexão abdominal, "
    "salto horizontal e corrida de 2.400 m (shuttle run consta da tabela de índices). "
    "Masculino: barra dinâmica mín. 8 reps; flexão abdominal mín. 45 em 1 min; salto horizontal mín. 1,70 m; "
    "shuttle run máx. 11,40 s; corrida 2.400 m máx. 12'36\"; natação 100 m máx. 1'50\". "
    "Feminino: barra isometria mín. 22 s; flexão abdominal mín. 40 em 1 min; salto mín. 1,30 m; "
    "shuttle run máx. 13,40 s; corrida 2.400 m máx. 14'49\"; natação 100 m máx. 2'00\". "
    "Exige atestado de cardiologista (com RQE) emitido nos 30 dias anteriores aos testes (item 14.4, c)."
)

EDITAL_CBMPE_2026 = {
    "_meta": {
        "criado_por": "jeyverson",
        "criado_em": "2026-10-29T09:00:00",
        "atualizado_por": "jeyverson",
        "atualizado_em": "2026-10-29T09:00:00",
        "arquivo_origem": "CBMPE2027.pdf (Edital de Abertura 002/2026 – DOE-PE 29/09/2026)",
    },
    "cargos": {
        "2º Tenente QOC (CFO)": DESCRICAO_TAF_2026,
        "Soldado QBMG": DESCRICAO_TAF_2026,
    },
    "provas": PROVAS_CBMPE_2026,
}

REGRAS_IMPORTANTES_2026 = [
    "Leve **atestado de cardiologista com RQE**, emitido nos **30 dias** anteriores aos testes, conforme o modelo do Anexo III (item 14.4, c). Sem ele você é eliminado.",
    "Não há segunda chamada. Se você se lesionar e não puder continuar durante o teste, é eliminado (itens 14.1.3 e 14.7.1). **Treinar sem se machucar é parte da prova.**",
    "**Corrida de 2.400 m:** pode caminhar, mas **não pode parar**. O relógio/GPS não vale como resultado oficial (item 14.14).",
    "**Barra:** 1 única tentativa, sem kipping, sem balanço e sem pausas para descansar (item 14.9).",
    "**Abdominal:** NÃO é o remador. É a flexão abdominal com braços cruzados no peito, mãos nos ombros e pés seguros pelo avaliador; os cotovelos tocam a coxa e as escápulas voltam ao solo (item 14.11).",
    "**Salto e shuttle run:** 2 tentativas, com 5 minutos de intervalo; vale a melhor (itens 14.12 e 14.13).",
    "**Atenção:** o item 14.3 cita \"flexão de braços\" e \"corrida de 50 metros\", mas a tabela de índices (14.1/14.2) traz barra fixa e shuttle run. Vale acompanhar retificações do edital.",
]

def sem_acento(txt: str) -> str:
    txt = unicodedata.normalize("NFKD", txt or "")
    return "".join(c for c in txt if not unicodedata.combining(c)).lower()

def fmt_tempo(seg) -> str:
    """Formata segundos: 11.4 -> 11,40 s ; 756 -> 12'36\" """
    if seg is None or pd.isna(seg):
        return "—"
    seg = float(seg)
    if seg < 60:
        return f"{seg:.2f} s".replace(".", ",") if seg != int(seg) else f"{int(seg)} s"
    m, s = divmod(round(seg), 60)
    return f"{m}'{s:02d}\""

def parse_tempo(texto):
    """Aceita '12:36', "12'36", '12m36', '1:50', '11.40', '11,40', '22'. Retorna segundos (float) ou None."""
    if texto is None:
        return None
    t = str(texto).strip().replace(",", ".").replace("”", "").replace('"', "").replace("''", "")
    if not t:
        return None
    m = re.match(r"^(\d+)\s*[:'m´`]\s*(\d{1,2}(?:\.\d+)?)\s*s?$", t)
    if m:
        return int(m.group(1)) * 60 + float(m.group(2))
    m = re.match(r"^(\d+(?:\.\d+)?)\s*s?$", t)
    if m:
        return float(m.group(1))
    return None

def parse_numero(texto):
    if texto is None:
        return None
    if isinstance(texto, (int, float)):
        return None if pd.isna(texto) else float(texto)
    t = str(texto).strip().replace(",", ".")
    t = re.sub(r"[^0-9.]", "", t)
    try:
        return float(t) if t else None
    except ValueError:
        return None

def fmt_valor(prova, v) -> str:
    if v is None or pd.isna(v):
        return "—"
    if prova.get("tipo_medida") == "tempo":
        return fmt_tempo(v)
    if prova.get("tipo_medida") == "distancia":
        return f"{float(v):.2f} m".replace(".", ",")
    return f"{int(round(float(v)))} reps"

def parse_valor(prova, texto):
    return parse_tempo(texto) if prova.get("tipo_medida") == "tempo" else parse_numero(texto)

STATUS_OPCOES = {"feito": "✅ Fiz", "parcial": "🟡 Parcial", "nao_fez": "❌ Não fiz"}

SENSACAO_OPCOES = {"facil": "😌 Fácil", "ok": "🙂 Ok", "dificil": "😣 Difícil"}

CAMPOS_DE_DADOS = ("reps_series", "seg_series", "reps_realizadas", "distancia_m", "tempo_seg", "duracao_min", "valor_m", "valor")

def tipo_registro(ex):
    """Tipo usado no registro. Exercícios de 'força' medidos em segundos (prancha,
    barra isométrica...) viram 'isometria' para anotar segundos, não repetições."""
    t = ex.get("tipo") or "forca"
    if t == "forca" and not ex.get("reps_series"):
        n = sem_acento(ex.get("nome", ""))
        r = sem_acento(str(ex.get("reps", "")))
        if any(k in n for k in ("prancha", "isometr", "sustenta")) or re.search(r"\d+\s*(s|seg|segundos?)\b", r):
            return "isometria"
    return t

def parse_series(texto, em_segundos=False):
    """'8 7 6 5' -> [8, 7, 6, 5]; em segundos aceita '45 40 1:05'. Retorna (lista, erro)."""
    t = (texto or "").strip()
    if not t:
        return [], None
    partes = [x for x in re.split(r"[\s;/,+\-]+", t) if x]
    valores = []
    for x in partes[:20]:
        if em_segundos:
            v = parse_tempo(x)
            if v is None or v < 0 or v > 3600:
                return None, f"'{x}' não é um tempo válido"
            valores.append(round(v, 1))
        else:
            if not x.isdigit() or int(x) > 500:
                return None, f"'{x}' não é um número de repetições válido"
            valores.append(int(x))
    return valores, None

def tem_dados(ex):
    return any(ex.get(k) not in (None, "", [], 0) for k in CAMPOS_DE_DADOS)

def resumo_series(ex):
    """Texto do resultado de força/isometria (aceita registros antigos)."""
    if ex.get("reps_series"):
        return " · ".join(str(x) for x in ex["reps_series"]) + f" reps (total {sum(ex['reps_series'])})"
    if ex.get("seg_series"):
        return " · ".join(fmt_tempo(x) for x in ex["seg_series"])
    if ex.get("series_realizadas") or ex.get("reps_realizadas"):
        return f"{ex.get('series_realizadas') or '—'} séries · melhor série {ex.get('reps_realizadas') or '—'} reps"
    return "—"

def etiquetas_execucao(ex):
    partes = []
    if ex.get("status"):
        partes.append(STATUS_OPCOES.get(ex["status"], ex["status"]))
    if ex.get("sensacao"):
        partes.append(SENSACAO_OPCOES.get(ex["sensacao"], ex["sensacao"]))
    if ex.get("variacao"):
        partes.append(f"variação: {ex['variacao']}")
    return " · ".join(partes)

def eixo_datas(fig, datas):
    """Datas no formato dd/mm/aa (sem horários estranhos quando há poucos pontos)."""
    u = sorted(pd.to_datetime(pd.Series(list(datas))).dropna().dt.normalize().unique())
    if 0 < len(u) <= 8:
        fig.update_xaxes(tickvals=u, ticktext=[pd.Timestamp(d).strftime("%d/%m/%y") for d in u])
    else:
        fig.update_xaxes(tickformat="%d/%m/%y")
    fig.update_xaxes(hoverformat="%d/%m/%Y")
    return fig

def meta_texto(prova, meta):
    return "—" if meta is None else fmt_valor(prova, meta)

def normalizar_edital(entrada):
    """Garante o formato {'_meta': {...}, 'cargos': {...}, 'provas': [...]}."""
    if isinstance(entrada, dict) and "cargos" in entrada and "_meta" in entrada:
        entrada.setdefault("provas", [])
        return entrada
    return {
        "_meta": {
            "criado_por": "desconhecido (cadastrado antes desta versão)",
            "criado_em": None,
            "atualizado_por": None,
            "atualizado_em": None,
            "arquivo_origem": None,
        },
        "cargos": entrada if isinstance(entrada, dict) else {},
        "provas": [],
    }

def provas_do_usuario(entrada_edital, sexo, incluir_natacao):
    """Provas que valem para este usuário (filtra por sexo e pela natação)."""
    lista = []
    for p in entrada_edital.get("provas", []) or []:
        alvo = p.get("sexo", "ambos")
        if sexo == "Feminino" and alvo == "M":
            continue
        if sexo == "Masculino" and alvo == "F":
            continue
        if p.get("natacao") and not incluir_natacao:
            continue
        lista.append(p)
    return lista

def meta_para(prova, sexo):
    if sexo == "Feminino":
        return prova.get("meta_fem")
    return prova.get("meta_masc") if prova.get("meta_masc") is not None else prova.get("meta_fem")

def atingiu(prova, valor, meta):
    if valor is None or meta is None:
        return None
    return valor >= meta if prova.get("melhor", "maior") == "maior" else valor <= meta

def inferir_prova_id(nome, tipo, ids_validos):
    """Tenta reconhecer, pelo nome do exercício, se ele é a própria prova do TAF."""
    n = sem_acento(nome)
    candidato = None
    if "shuttle" in n:
        candidato = "shuttle_run"
    elif "salto" in n and "horizontal" in n:
        candidato = "salto_horizontal"
    elif "natac" in n and "100" in n:
        candidato = "natacao_100m"
    elif "flexao abdominal" in n or "abdominal 1 min" in n:
        candidato = "flexao_abdominal"
    elif tipo == "corrida" and ("2400" in n.replace(".", "") or "2,4 km" in n or "2.4 km" in n):
        candidato = "corrida_2400m"
    elif "barra" in n:
        variacoes_assistidas = ["negativa", "excentric", "australiana", "remada", "elastic", "assistid", "banco"]
        if any(v in n for v in variacoes_assistidas):
            candidato = None
        elif "isometr" in n or "suspens" in n:
            candidato = "barra_isometria"
        else:
            candidato = "barra_dinamica"
    return candidato if candidato in ids_validos else None

def valor_do_exercicio(ex, prova):
    """Extrai, de um exercício registrado, o valor que conta para a prova."""
    if ex.get("valor") is not None:  # registro de simulado
        return ex.get("valor")
    medida = prova.get("tipo_medida")
    tipo = ex.get("tipo")
    if medida == "repeticoes":
        v = ex.get("reps_realizadas")
        return v if v else None
    if medida == "tempo":
        if tipo == "corrida":
            dist = ex.get("distancia_m")
            # Só conta como prova se a distância for de fato a da prova (±2%).
            if prova["id"] == "corrida_2400m" and dist and abs(dist - 2400) <= 48:
                return ex.get("tempo_seg") or None
            return None
        return ex.get("tempo_seg") or None
    if medida == "distancia":
        return ex.get("valor_m") or None
    return None

def linhas_por_prova(historico, provas):
    """Monta uma tabela (data, prova_id, valor, origem) a partir do histórico."""
    mapa = {p["id"]: p for p in provas}
    linhas = []
    for item in historico:
        for ex in item.get("exercicios_realizados") or []:
            pid = ex.get("prova_id") or inferir_prova_id(ex.get("nome", ""), ex.get("tipo"), mapa.keys())
            if pid not in mapa:
                continue
            v = valor_do_exercicio(ex, mapa[pid])
            if v is None:
                continue
            linhas.append({
                "data": item.get("data"),
                "prova_id": pid,
                "valor": float(v),
                "origem": "Simulado" if item.get("tipo_registro") == "simulado" else "Treino",
            })
    return pd.DataFrame(linhas, columns=["data", "prova_id", "valor", "origem"])

ORDEM_SIMULADO = ["barra_dinamica", "barra_isometria", "shuttle_run", "natacao_100m",
                  "flexao_abdominal", "salto_horizontal", "corrida_2400m"]

def provas_na_ordem_do_simulado(provas):
    """Ordem do edital (1º dia e depois 2º dia), tudo num dia só; a corrida de 2.400 m fica por último."""
    def chave(p):
        if p["id"] in ORDEM_SIMULADO:
            return ORDEM_SIMULADO.index(p["id"])
        return ORDEM_SIMULADO.index("corrida_2400m") - 0.5  # provas extras: antes da corrida longa
    return sorted(provas, key=chave)

def _data(txt):
    try:
        return datetime.date.fromisoformat(str(txt)[:10])
    except (TypeError, ValueError):
        return None

def status_simulado(historico, config, hoje=None):
    """Decide se hoje é um bom dia para o simulado.
    Regras (sugestão de treino, não do edital): 1º simulado logo (ponto de partida);
    depois a cada 4 semanas (a cada 2 nas últimas 6 semanas antes do TAF); nunca nos
    6 dias antes da prova; e só depois de um dia sem treino, para medir sua capacidade real."""
    hoje = hoje or datetime.date.today()
    historico = historico or []
    sims = sorted(d for d in (_data(h.get("data")) for h in historico if h.get("tipo_registro") == "simulado") if d)
    treinos = sorted(d for d in (_data(h.get("data")) for h in historico if h.get("tipo_registro") != "simulado") if d)
    data_taf = _data((config or {}).get("data_taf"))
    dias_taf = (data_taf - hoje).days if data_taf else None

    if dias_taf is not None and 0 <= dias_taf <= 6:
        return {"situacao": "perto_prova", "proximo": None,
                "msg": f"Faltam {dias_taf} dia(s) para o TAF: não faça simulado agora. Treine leve e chegue descansado."}
    intervalo = 14 if dias_taf is not None and dias_taf <= 42 else 28
    proximo = hoje if not sims else sims[-1] + datetime.timedelta(days=intervalo)
    if data_taf and dias_taf is not None and dias_taf > 6 and (data_taf - proximo).days < 7:
        proximo = data_taf - datetime.timedelta(days=10)  # último simulado ~10 dias antes da prova
        if sims and (proximo - sims[-1]).days < 7:
            return {"situacao": "em_dia", "proximo": None,
                    "msg": "Último simulado já feito. Agora é manter o treino e chegar descansado ao TAF."}
    primeiro = not sims
    if proximo > hoje:
        return {"situacao": "em_dia", "proximo": proximo,
                "msg": f"Próximo simulado sugerido a partir de {proximo:%d/%m/%Y}."}
    ultimo_treino = treinos[-1] if treinos else None
    if ultimo_treino and (hoje - ultimo_treino).days < 2:
        livre = ultimo_treino + datetime.timedelta(days=2)
        quando = "amanhã" if livre == hoje + datetime.timedelta(days=1) else f"em {livre:%d/%m}"
        return {"situacao": "pendente", "proximo": livre,
                "msg": (f"{'Primeiro simulado' if primeiro else 'Simulado'} pendente. Faça depois de um dia sem treino: "
                        f"se não treinar até lá, {quando} será um bom dia.")}
    return {"situacao": "hoje", "proximo": hoje,
            "msg": ("📣 Hoje é um bom dia para o seu PRIMEIRO simulado do TAF — ele vira seu ponto de partida."
                    if primeiro else "📣 Hoje é um bom dia para o simulado do TAF.")}

def analise_provas(historico, provas, sexo, data_taf=None):
    """Para cada prova: valor atual, distância até o índice (%) e projeção simples
    (tendência em linha reta dos últimos registros). Ordena da mais distante para a mais perto."""
    df = linhas_por_prova(historico or [], provas)
    if not df.empty:
        df["data"] = pd.to_datetime(df["data"], errors="coerce")
        df = df.dropna(subset=["data"])
    data_taf = _data(data_taf) if data_taf else None
    saida = []
    for p in provas:
        meta = meta_para(p, sexo)
        maior = p.get("melhor") == "maior"
        d = df[df["prova_id"] == p["id"]] if not df.empty else df
        item = {"prova": p, "meta": meta, "atual": None, "gap": None, "projecao": "Sem registro ainda."}
        if d.empty or meta in (None, 0):
            saida.append(item)
            continue
        # melhor valor de cada dia
        por_dia = (d.groupby("data")["valor"].max() if maior else d.groupby("data")["valor"].min()).sort_index()
        atual = float(por_dia.iloc[-1])
        gap = (meta - atual) / meta if maior else (atual - meta) / meta
        item.update({"atual": atual, "gap": gap})
        if atingiu(p, atual, meta):
            item["projecao"] = "✅ Índice já atingido — agora é manter."
        else:
            pts = por_dia.iloc[-6:]
            dias = (pts.index - pts.index[0]).days.values.astype(float)
            if len(pts) < 2 or dias[-1] < 14:
                item["projecao"] = "Projeção a partir de 2 registros com pelo menos 2 semanas de intervalo."
            else:
                n = len(dias)
                mx, my = dias.mean(), pts.values.mean()
                cov = ((dias - mx) * (pts.values - my)).sum()
                var = ((dias - mx) ** 2).sum()
                inclinacao = cov / var if var else 0.0
                melhorando = inclinacao > 0 if maior else inclinacao < 0
                if not melhorando or abs(inclinacao) < 1e-9:
                    item["projecao"] = "⚠️ Sem melhora nos últimos registros — vale rever o treino desta prova."
                else:
                    faltam_dias = (meta - atual) / inclinacao
                    quando = pts.index[-1].date() + datetime.timedelta(days=int(round(faltam_dias)))
                    if data_taf and quando > data_taf:
                        item["projecao"] = (f"⚠️ No ritmo atual, chegaria ao índice só por volta de {quando:%m/%Y} — "
                                            f"depois do TAF ({data_taf:%d/%m/%Y}). Precisa acelerar.")
                    else:
                        item["projecao"] = f"📈 No ritmo atual, índice por volta de {quando:%m/%Y}."
        saida.append(item)
    saida.sort(key=lambda x: (x["gap"] is None, -(x["gap"] or 0)))
    return saida

def texto_prioridades(analise):
    linhas = []
    for k, a in enumerate([x for x in analise if x["gap"] is not None], start=1):
        p = a["prova"]
        situacao = "índice atingido" if a["gap"] <= 0 else f"faltam {a['gap'] * 100:.0f}% para o índice"
        linhas.append(f"{k}. {p['nome']}: atual {fmt_valor(p, a['atual'])}, índice {meta_texto(p, a['meta'])} ({situacao})")
    sem = [a["prova"]["nome"] for a in analise if a["gap"] is None]
    txt = ("Prioridades pelos últimos resultados (mais longe do índice primeiro):\n" + "\n".join(linhas)) if linhas else \
        "Prioridades: ainda não há resultados das provas (o 1º simulado vai mostrar)."
    if sem:
        txt += "\nProvas ainda sem resultado: " + ", ".join(sem) + "."
    return txt

def medidas_ordenadas(medidas):
    return sorted([m for m in (medidas or []) if m.get("data")], key=lambda m: m["data"])


# ---- acrescentado em 25/12/2026 (etapa 5): textos para a IA, plano e simulado — copiados do app do TAF.
# Única mudança: a IA chega como função `ia(prompt) -> texto` (no app de estudos, o Gemini por REST).
import json

def descrever_provas_para_ia(provas, sexo):
    if not provas:
        return "Índices oficiais do TAF: não cadastrados (NÃO invente índices)."
    linhas = []
    for p in provas:
        meta = meta_para(p, sexo)
        sentido = "mínimo" if p.get("melhor") == "maior" else "máximo"
        linhas.append(f"- [{p['id']}] {p['nome']}: {sentido} {meta_texto(p, meta)}. {p.get('observacao', '')}")
    return "Provas e índices oficiais do TAF que se aplicam a este aluno:\n" + "\n".join(linhas)

def descrever_perfil_fisico(perfil: dict) -> str:
    if not perfil:
        return ""
    partes = []
    if perfil.get("idade"):
        partes.append(f"{perfil['idade']} anos")
    if perfil.get("sexo") and perfil["sexo"] != "Prefiro não informar":
        partes.append(f"sexo {perfil['sexo']}")
    if perfil.get("altura_cm") and perfil.get("peso_kg"):
        partes.append(f"{perfil['altura_cm']:.0f}cm e {perfil['peso_kg']:.1f}kg")
    if perfil.get("nivel_atividade"):
        partes.append(f"nível de atividade atual: {perfil['nivel_atividade']}")
    if perfil.get("pratica_corrida"):
        dist = perfil.get("corrida_atual_distancia_m")
        tempo_seg = perfil.get("corrida_atual_tempo_seg")
        if dist and tempo_seg:
            partes.append(f"hoje consegue correr aproximadamente {dist}m em {tempo_seg // 60} min")
        else:
            partes.append("já consegue correr continuamente")
    else:
        partes.append("ainda NÃO consegue correr continuamente sem parar (iniciante em corrida)")
    if perfil.get("restricoes_saude"):
        partes.append(f"restrições/lesões relatadas: {perfil['restricoes_saude']}")
    return "Perfil físico do aluno: " + "; ".join(partes) + "."

def descrever_medidas(medidas) -> str:
    """Resumo das medidas semanais (peso, cintura, FC de repouso) para a IA."""
    ms = medidas_ordenadas(medidas)[-8:]
    if not ms:
        return "Medidas semanais: ainda não registradas."
    linhas = []
    for m in ms:
        partes = []
        if m.get("peso_kg"):
            partes.append(f"peso {m['peso_kg']:.1f} kg")
        if m.get("cintura_cm"):
            partes.append(f"cintura {m['cintura_cm']:.1f} cm")
        if m.get("fc_repouso"):
            partes.append(f"FC de repouso {int(m['fc_repouso'])} bpm")
        if m.get("obs"):
            partes.append(f"obs: {m['obs']}")
        linhas.append(f"- {m['data']}: " + ", ".join(partes))
    return ("Medidas semanais do aluno (da mais antiga para a mais recente). Use como sinal de adaptação "
            "(ex.: FC de repouso subindo + cansaço relatado = sinal para aliviar a carga):\n" + "\n".join(linhas))

def resumo_ciclo_para_ia(historico, ciclo_id):
    itens = [h for h in historico if ciclo_id is not None and h.get("ciclo_id") == ciclo_id] or historico[-6:]
    linhas = []
    for h in itens[-8:]:
        partes = []
        for ex in h.get("exercicios_realizados") or []:
            tags = etiquetas_execucao(ex)
            tags = f" [{tags}]" if tags else ""
            if ex.get("status") == "nao_fez":
                partes.append(f"{ex['nome']}: NÃO FEITO{tags}")
            elif ex.get("tipo") in ("forca", "isometria") and (ex.get("reps_series") or ex.get("seg_series")
                                                                or ex.get("reps_realizadas")):
                partes.append(f"{ex['nome']}: {resumo_series(ex)}{tags}")
            elif ex.get("tipo") == "corrida" and ex.get("distancia_m"):
                txt = f"{ex['nome']}: {ex['distancia_m']}m em {fmt_tempo(ex.get('tempo_seg'))}"
                if ex.get("tiros_seg"):
                    txt = (f"{ex['nome']}: {len(ex['tiros_seg'])} tiros de {ex.get('dist_tiro_m') or '?'} m "
                           f"(só tempo correndo): " + ", ".join(fmt_tempo(v) for v in ex["tiros_seg"]))
                elif ex.get("voltas_seg"):
                    txt += (f" (voltas de {ex.get('pista_m') or '?'} m: "
                            + ", ".join(fmt_tempo(v) for v in ex["voltas_seg"]) + ")")
                partes.append(txt + tags)
            elif ex.get("tipo") in ("cronometrado",) and ex.get("tempo_seg"):
                partes.append(f"{ex['nome']}: {fmt_tempo(ex['tempo_seg'])}")
            elif ex.get("tipo") == "distancia" and ex.get("valor_m"):
                partes.append(f"{ex['nome']}: {ex['valor_m']} m")
            elif ex.get("valor") is not None:
                partes.append(f"{ex['nome']}: {ex['valor']}")
        obs = f" | obs: {h['obs']}" if h.get("obs") else ""
        esforco = f", esforço {h['rpe']}/10" if h.get("rpe") is not None else ""
        linhas.append(f"- {h.get('data')} ({h.get('treino')}){esforco}: " + "; ".join(partes) + obs)
    return "\n".join(linhas) if linhas else "Sem registros ainda."

def _extrair_json(txt):
    txt = (txt or "").strip()
    if "```json" in txt:
        txt = txt.split("```json")[1].split("```")[0].strip()
    elif "```" in txt:
        txt = txt.split("```")[1].split("```")[0].strip()
    return json.loads(txt)

def perfil_fisico_completo(perfil: dict) -> bool:
    if not perfil:
        return False
    obrigatorios = ["idade", "altura_cm", "peso_kg", "nivel_atividade"]
    return all(perfil.get(c) not in (None, "", 0) for c in obrigatorios)

def plano_padrao():
    """Plano de adaptação usado apenas quando o usuário ainda não gerou um
    treino personalizado. Pensado para quem está saindo do sedentarismo."""
    return {
        "ciclo_id": 1,
        "criado_em": str(datetime.date.today()),
        "gerado_por_ia": False,
        "treinos": [
            {
                "id": 1, "dia_nome": "Dia 1 - Adaptação: força geral + caminhada/trote", "concluido": False, "data_conclusao": None,
                "exercicios": [
                    {"nome": "Aquecimento e mobilidade", "series": 1, "reps": "8 min", "detalhes": "Caminhada leve e mobilidade de ombros, quadril e tornozelos", "tipo": "tempo"},
                    {"nome": "Remada australiana (barra baixa)", "series": 3, "reps": "6 a 10", "detalhes": "Corpo alinhado; pare 2 reps antes da falha", "tipo": "forca"},
                    {"nome": "Abdominal (padrão do edital)", "series": 3, "reps": "10 a 15", "detalhes": "Cotovelos tocam a coxa, escápulas voltam ao solo", "tipo": "forca"},
                    {"nome": "Caminhada com trotes", "series": 1, "reps": "20 min", "detalhes": "1 min trote / 2 min caminhada", "tipo": "tempo"},
                ],
            },
            {
                "id": 2, "dia_nome": "Dia 2 - Adaptação: pernas, core e explosão leve", "concluido": False, "data_conclusao": None,
                "exercicios": [
                    {"nome": "Aquecimento e mobilidade", "series": 1, "reps": "8 min", "detalhes": "Inclua 2x10 polichinelos", "tipo": "tempo"},
                    {"nome": "Agachamento livre", "series": 3, "reps": "10 a 15", "detalhes": "Cadência controlada", "tipo": "forca"},
                    {"nome": "Prancha ventral", "series": 3, "reps": "20 a 30 s", "detalhes": "Coluna neutra", "tipo": "forca"},
                    {"nome": "Saltos verticais leves (educativo)", "series": 3, "reps": "5", "detalhes": "Aterrissagem suave, sem dor nos joelhos", "tipo": "forca"},
                ],
            },
            {
                "id": 3, "dia_nome": "Dia 3 - Adaptação: barra + corrida contínua leve", "concluido": False, "data_conclusao": None,
                "exercicios": [
                    {"nome": "Aquecimento e mobilidade", "series": 1, "reps": "8 min", "detalhes": "Trote leve", "tipo": "tempo"},
                    {"nome": "Barra negativa (com banco)", "series": 3, "reps": "3 a 5", "detalhes": "Descida de 3 a 5 segundos", "tipo": "forca"},
                    {"nome": "Corrida/caminhada contínua", "series": 1, "reps": "20 min", "detalhes": "Ritmo em que dá para conversar. Anote distância e tempo", "tipo": "corrida"},
                ],
            },
        ],
    }

def repetir_plano(plano):
    """Cópia do plano atual com tudo desmarcado (usado quando a IA não está disponível)."""
    novo = json.loads(json.dumps(plano))
    novo["ciclo_id"] = plano.get("ciclo_id", 1) + 1
    novo["criado_em"] = str(datetime.date.today())
    for t in novo.get("treinos", []):
        t["concluido"] = False
        t["data_conclusao"] = None
    return novo

def _texto_valor(p, v):
    if v is None:
        return ""
    if p.get("tipo_medida") == "tempo":
        return texto_tempo(v)
    if p.get("tipo_medida") == "distancia":
        return f"{v:.2f}".replace(".", ",")
    return str(int(round(v)))

def _distancia_meta(p, v, meta):
    if v is None or meta is None:
        return ""
    if atingiu(p, v, meta):
        return "✅ índice atingido"
    falta = abs(meta - v)
    if p.get("tipo_medida") == "tempo":
        return f"faltam {fmt_tempo(falta)} para o índice"
    if p.get("tipo_medida") == "distancia":
        return f"faltam {falta:.2f} m para o índice".replace(".", ",")
    return f"faltam {int(round(falta))} reps para o índice"

def _melhor(p, valores):
    valores = [v for v in valores if v is not None]
    if not valores:
        return None
    return max(valores) if p.get("melhor") == "maior" else min(valores)

def texto_tempo(seg):
    seg = float(seg)
    if seg < 60:
        return f"{seg:.2f}"
    return f"{int(seg // 60)}:{seg % 60:05.2f}"

def contexto_ia_disponivel(dados, editais_globais):
    """Retorna (edital, cargo, descricao_taf, entrada) se o usuário tiver cargo ativo válido."""
    edital, cargo = dados.get("edital_ativo"), dados.get("cargo_ativo")
    if not (edital and cargo):
        return None
    entrada = normalizar_edital(editais_globais.get(edital, {}))
    descricao = entrada.get("cargos", {}).get(cargo)
    if not descricao:
        return None
    return edital, cargo, descricao, entrada

def gerar_treino_personalizado(edital, cargo, descricao_taf, provas, perfil_fisico, config, historico, ciclo_id,
                               ciclo_resumo=None, medidas=None, ia=None):
    """Chama a IA para montar o plano do ciclo (semana) `ciclo_id`. Retorna (plano, erro).
    `ciclo_resumo` = semana cujos registros/comentários a IA avalia (padrão: a semana anterior)."""
    if ciclo_resumo is None:
        ciclo_resumo = ciclo_id - 1
    if ia is None:
        return None, "GEMINI_API_KEY não configurada nos Secrets do Streamlit."

    sexo = (perfil_fisico or {}).get("sexo")
    dias = int(config.get("dias_por_semana", 3))
    semanas_restantes = ""
    if config.get("data_taf"):
        try:
            d = datetime.date.fromisoformat(config["data_taf"])
            semanas_restantes = f"Faltam cerca de {max(0, (d - datetime.date.today()).days // 7)} semanas para o TAF."
        except ValueError:
            pass
    natacao = (
        "Pode incluir natação." if config.get("incluir_natacao")
        else "NÃO inclua natação nem treino em piscina nesta fase (decisão do aluno)."
    )
    ids_validos = [p["id"] for p in provas]

    prompt = f"""
    Você é um preparador físico especialista em TAF de concursos militares brasileiros.
    Monte o plano da SEMANA {ciclo_id} de treino, com exatamente {dias} dias de treino.

    Concurso: {edital} — cargo: {cargo}
    {descricao_taf}
    {descrever_provas_para_ia(provas, sexo)}
    {semanas_restantes}

    {descrever_perfil_fisico(perfil_fisico)}
    {descrever_medidas(medidas)}
    {texto_prioridades(analise_provas(historico, provas, sexo, config.get("data_taf")))}
    Dê mais volume e atenção às 1 ou 2 provas mais distantes do índice, sem abandonar as demais;
    nas provas com índice já atingido, faça só manutenção.
    Simulado do TAF (o aluno faz à parte, todas as provas num dia só): {status_simulado(historico, config)["msg"]}
    Se o simulado estiver pendente ou previsto para esta semana, deixe a semana um pouco mais leve e NÃO programe
    treino pesado de pernas ou corrida intensa no dia anterior; o simulado substitui um treino forte da semana.
    Observações do aluno: {config.get('observacoes') or 'nenhuma'}
    {natacao}

    Resultados registrados recentemente (use para calibrar a progressão):
    {resumo_ciclo_para_ia(historico, ciclo_resumo)}

    REGRAS OBRIGATÓRIAS:
    1. Segurança em primeiro lugar: progressão gradual (no máximo ~10% de aumento de volume por semana).
       Se o esforço percebido recente foi alto (8 a 10) ou houve dor relatada, mantenha ou reduza a carga.
       A cada 4ª semana, faça uma semana mais leve (recuperação).
    2. Se o aluno for sedentário/iniciante, priorize adaptação (caminhada/trote intercalado, variações assistidas).
    3. Treine especificamente para as provas acima e use a técnica de execução descrita pelo edital.
    4. NÃO invente índices oficiais. Use apenas os informados acima.
    5. Quando um exercício for a execução da própria prova (teste ou simulado), preencha "prova_id"
       com um destes valores: {ids_validos}. Caso contrário, use null.
    6. Se houver restrições de saúde, adapte os exercícios e indique cautela no campo "detalhes".
    7. ABDOMINAL: a prova do CBMPE NÃO é o abdominal remador. NUNCA prescreva "abdominal remador".
       Treine o movimento da prova (item 14.11): braços cruzados no peito, mãos nos ombros, pés presos
       (parceiro ou apoio firme), cotovelos tocando a coxa e escápulas voltando ao solo. Nas séries comuns,
       chame o exercício de "Abdominal padrão do edital" (prova_id null); só use prova_id "flexao_abdominal"
       no teste de 1 minuto valendo como simulado. Como complemento, pode usar prancha e outros exercícios de core.
    8. Nos registros, cada exercício pode trazer execução (Fiz/Parcial/Não fiz), sensação (Fácil/Ok/Difícil),
       repetições ou segundos de CADA série e a variação usada. Exercício "Fácil" e completo → progrida;
       "Difícil", "Parcial" ou queda grande entre a 1ª e a última série → mantenha ou reduza; "Não fiz" → reavalie.
       Use "isometria" (segundos por série) para prancha e barra isométrica.

    Retorne ESTRITAMENTE um JSON válido (nada fora do JSON), no formato:
    {{"treinos": [{{"dia_nome": "Dia 1 - ...", "exercicios": [
        {{"nome": "...", "series": 3, "reps": "...", "detalhes": "...", "tipo": "forca", "prova_id": null}}
    ]}}]}}
    "tipo" deve ser um de: "forca" (séries/repetições), "isometria" (sustentação em segundos por série:
    prancha, barra isométrica), "corrida" (distância + tempo),
    "tempo" (duração livre: aquecimento, caminhada, mobilidade), "cronometrado" (tempo de uma
    execução: shuttle run, isometria na barra) ou "distancia" (marca em metros: salto horizontal).
    """
    try:
        estrutura = _extrair_json(ia(prompt))
        treinos_ia = estrutura.get("treinos")
        if not isinstance(treinos_ia, list) or not treinos_ia:
            return None, "A IA não retornou treinos em um formato reconhecível."

        treinos_formatados = []
        for t in treinos_ia:
            exercicios = t.get("exercicios") or []
            if not exercicios:
                continue
            treinos_formatados.append({
                "id": len(treinos_formatados) + 1,
                "dia_nome": t.get("dia_nome", f"Dia {len(treinos_formatados) + 1}"),
                "concluido": False,
                "data_conclusao": None,
                "exercicios": [
                    {
                        "nome": ex.get("nome", "Exercício"),
                        "series": ex.get("series", 1),
                        "reps": str(ex.get("reps", "")),
                        "detalhes": ex.get("detalhes", ""),
                        "tipo": ex.get("tipo") if ex.get("tipo") in TIPOS_EXERCICIO else "forca",
                        "prova_id": ex.get("prova_id") if ex.get("prova_id") in ids_validos else None,
                    }
                    for ex in exercicios
                ],
            })
        if not treinos_formatados:
            return None, "A IA retornou uma estrutura sem exercícios válidos."
        return {
            "ciclo_id": ciclo_id,
            "criado_em": str(datetime.date.today()),
            "gerado_por_ia": True,
            "edital_base": edital,
            "cargo_base": cargo,
            "treinos": treinos_formatados,
        }, None
    except json.JSONDecodeError:
        return None, "A IA não retornou um JSON válido. Tente novamente."
    except Exception as e:
        return None, str(e)

def avancar_ciclo(dados, usar_ia=True, ia=None, editais_globais=None):
    """AUTOMAÇÃO: arquiva o ciclo concluído e monta o próximo, com progressão.
    Retorna uma mensagem para o usuário."""
    plano_atual = dados.get("plano_semanal") or plano_padrao()
    arquivo = dados.setdefault("ciclos_anteriores", [])
    arquivo.append({
        "ciclo_id": plano_atual.get("ciclo_id", 1),
        "criado_em": plano_atual.get("criado_em"),
        "encerrado_em": str(datetime.date.today()),
        "gerado_por_ia": plano_atual.get("gerado_por_ia", False),
        "treinos": [{"dia_nome": t.get("dia_nome"), "data_conclusao": t.get("data_conclusao")} for t in plano_atual.get("treinos", [])],
    })
    dados["ciclos_anteriores"] = arquivo[-26:]
    proximo_id = plano_atual.get("ciclo_id", 1) + 1

    ctx = contexto_ia_disponivel(dados, editais_globais or {})
    perfil = dados.get("perfil_fisico", {})
    if usar_ia and ia is not None and ctx and perfil_fisico_completo(perfil):
        edital, cargo, descricao, entrada = ctx
        cfg = dados.get("config_treino", {})
        provas = provas_do_usuario(entrada, perfil.get("sexo"), cfg.get("incluir_natacao", False))
        novo, erro = gerar_treino_personalizado(
            edital, cargo, descricao, provas, perfil, cfg, dados.get("historico_evolucoes", []), proximo_id,
            medidas=dados.get("medidas"), ia=ia,
        )
        if novo:
            dados["plano_semanal"] = novo
            return f"🤖 Semana {proximo_id} montada automaticamente pela IA, com progressão baseada nos seus registros."
        dados["plano_semanal"] = repetir_plano(plano_atual)
        return f"⚠️ A IA não respondeu ({erro}). Repeti a semana anterior como semana {proximo_id}; tente gerar de novo depois."
    dados["plano_semanal"] = repetir_plano(plano_atual)
    return f"🔁 Semana {proximo_id} criada repetindo os mesmos treinos."

# ---- acrescentado em 25/12/2026 (cronômetros): copiados do app do TAF sem alteração.
def eh_tiros(ex):
    """Treino intervalado (vários tiros com descanso): ex. '5x tiros de 400 m'."""
    if (ex.get("tipo") or "") != "corrida":
        return False
    n = sem_acento(f"{ex.get('nome', '')} {ex.get('reps', '')}")
    try:
        series = int(ex.get("series") or 1)
    except (TypeError, ValueError):
        series = 1
    return "tiro" in n or "intervalad" in n or "sprint" in n or series > 1

def distancia_do_tiro(ex):
    m = re.search(r"(\d{2,4})\s*m\b", f"{ex.get('nome', '')} {ex.get('reps', '')}")
    v = int(m.group(1)) if m else 400
    return v if 20 <= v <= 5000 else 400

def alvo_corrida(ex):
    """Sugere a meta de distância da corrida a partir do exercício (ex.: '2.400 m')."""
    if ex.get("prova_id") == "corrida_2400m":
        return 2400
    m = re.search(r"(\d{1,2}\.\d{3}|\d{2,5})\s*m\b", f"{ex.get('nome', '')} {ex.get('reps', '')}")
    if m:
        v = int(m.group(1).replace(".", ""))
        return v if 100 <= v <= 20000 else None
    return None

def eh_abdominal(ex):
    """Abdominal do edital (séries comuns ou o teste de 1 minuto), registrado em repetições."""
    n = sem_acento(ex.get("nome", ""))
    return (ex.get("prova_id") == "flexao_abdominal"
            or ("abdominal" in n and "remador" not in n and tipo_registro(ex) == "forca"))

# ---- acrescentado em 25/12/2026 (etapa 6): copiado do app do TAF sem alteração.
def slug(txt: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", sem_acento(txt)).strip("_")
    return s or "prova"

# ---- acrescentado em 25/12/2026 (proteção do perfil): PIN do app do TAF, copiado sem alteração.
import hashlib
import hmac
PIN_ITER = 200_000

def conferir_pin(pin: str, dados: dict) -> bool:
    reg = dados.get("pin")
    if isinstance(reg, dict) and reg.get("sal") and reg.get("hash"):
        h = hashlib.pbkdf2_hmac(
            "sha256", pin.encode("utf-8"), bytes.fromhex(reg["sal"]), int(reg.get("iter", PIN_ITER))
        ).hex()
        return hmac.compare_digest(h, reg["hash"])
    if dados.get("pin_hash"):  # formato antigo (SHA-256 sem sal)
        return hmac.compare_digest(hashlib.sha256(pin.encode("utf-8")).hexdigest(), dados["pin_hash"])
    return False

def tem_pin(dados: dict) -> bool:
    return bool(dados.get("pin") or dados.get("pin_hash"))
