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

