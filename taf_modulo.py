"""
🏃 Treino (TAF) dentro do app de estudos — NOVO (25/12/2026).

Lê e grava o MESMO arquivo que o app do TAF usa (dados_<perfil>.json no repositório de dados
do GitHub), no mesmo formato. Assim os dois apps funcionam juntos durante a mudança.

Etapa 1: quadro "Treino de hoje" na tela Hoje (só leitura).
Etapa 2: página 🏃 Treino → registrar o treino de hoje (exercício por exercício).
Próximas etapas: plano da semana, medidas, evolução, simulado, IA e editais.

Regra de segurança ao gravar: o app SEMPRE relê o arquivo na hora de salvar e só grava se o
treino ainda for o próximo pendente. Se o arquivo mudou no meio do caminho (ex.: você salvou
pelo app do TAF), nada é sobrescrito: o app pede para recarregar.
"""
import base64
import datetime
import json
import re
import unicodedata

import requests
import streamlit as st

# ----------------------------------------------------------------------------- leitura/gravação
def _url(repo, perfil):
    return f"https://api.github.com/repos/{repo}/contents/dados_{perfil}.json"

def _cab(token):
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}

def ler_agora(repo, token, perfil):
    """(dados, sha, erro) — sempre direto do GitHub, sem guardar em memória."""
    try:
        r = requests.get(_url(repo, perfil), headers=_cab(token), timeout=15)
    except Exception as e:
        return None, None, f"falha de rede ao ler o TAF ({e})"
    if r.status_code == 404:
        return None, None, (f"não achei o perfil “{perfil}” no app do TAF. Confira o nome "
                            "(o mesmo que você digita para entrar lá)")
    if r.status_code != 200:
        return None, None, f"erro {r.status_code} ao ler o TAF. Confira o token e o repositório nos Secrets"
    try:
        res = r.json()
        return json.loads(base64.b64decode(res["content"]).decode("utf-8")), res["sha"], None
    except Exception as e:
        return None, None, f"o arquivo do TAF veio num formato inesperado ({e})"

@st.cache_data(ttl=300, show_spinner=False)
def ler(repo, token, perfil):
    """(dados, erro) — guardado por 5 minutos, para a tela abrir rápido."""
    dados, _, erro = ler_agora(repo, token, perfil)
    return dados, erro

def _gravar(repo, token, perfil, dados, sha, mensagem):
    """(ok, erro). Sem 'forçar': se o arquivo mudou desde a leitura, não grava."""
    corpo = {"message": mensagem, "sha": sha,
             "content": base64.b64encode(json.dumps(dados, ensure_ascii=False, indent=2).encode("utf-8")).decode()}
    try:
        r = requests.put(_url(repo, perfil), headers=_cab(token), json=corpo, timeout=20)
    except Exception as e:
        return False, f"falha de rede ao salvar ({e})"
    if r.status_code in (200, 201):
        return True, None
    if r.status_code in (409, 422):
        return False, ("o arquivo do treino mudou enquanto você preenchia (talvez pelo app do TAF). "
                       "Nada foi sobrescrito. Toque em 🔄 Recarregar e confira")
    return False, f"erro {r.status_code} ao salvar: {r.text[:150]}"


def atualizar(repo, token, perfil, mudar, mensagem):
    """Relê o arquivo, aplica `mudar(dados)` (que devolve None ou um texto de erro) e grava.
    Se outro app salvou no meio do caminho, relê e aplica de novo (1 vez), sem apagar o que o outro salvou."""
    for _ in range(2):
        dados, sha, erro = ler_agora(repo, token, perfil)
        if erro:
            return False, erro
        erro = mudar(dados)
        if erro:
            return False, erro
        ok, erro = _gravar(repo, token, perfil, dados, sha, mensagem)
        if ok:
            ler.clear()
            return True, None
        if "mudou enquanto" not in (erro or ""):
            return False, erro
    return False, erro

# ----------------------------------------------------------------------------- resumo do dia
def resumo_do_dia(dados, tipo_dia, hoje):
    """O que mostrar hoje, conforme a escala. Função pura (sem tela)."""
    plano = (dados or {}).get("plano_semanal") or {}
    treinos = plano.get("treinos") or []
    feitos = [t for t in treinos if t.get("concluido")]
    feito_hoje = [t for t in feitos if t.get("data_conclusao") == hoje.isoformat()]
    pend = next((t for t in treinos if not t.get("concluido")), None)
    conselho = {
        "servico": "🚓 Dia de serviço: **sem treino**. Se o posto permitir, só alongamento e mobilidade leve.",
        "pos": "😴 Pós-serviço: descanse primeiro. Se dormiu bem, faça o treino em ritmo leve; se não, "
               "deixe para amanhã — o plano é em sequência, nada se perde.",
        "livre": "📚 Dia livre: **dia de treinar**. Encaixe o treino antes ou depois do bloco de estudo mais pesado.",
        "folga": "🛌 Dia sem estudo: ótimo dia para treinar com calma.",
    }.get(tipo_dia, "Faça o próximo treino do seu plano quando puder.")
    return {"semana": plano.get("ciclo_id", 1), "total": len(treinos), "feitos": len(feitos),
            "feito_hoje": feito_hoje, "pendente": pend, "conselho": conselho}

# ----------------------------------------------------------------------------- registro (igual ao app do TAF)
STATUS_OPCOES = {"feito": "✅ Fiz", "parcial": "🟡 Parcial", "nao_fez": "❌ Não fiz"}
SENSACAO_OPCOES = {"facil": "😌 Fácil", "ok": "🙂 Ok", "dificil": "😣 Difícil"}
CAMPOS_DE_DADOS = ("reps_series", "seg_series", "reps_realizadas", "distancia_m", "tempo_seg", "duracao_min",
                   "valor_m", "valor")

def sem_acento(txt):
    txt = unicodedata.normalize("NFKD", txt or "")
    return "".join(c for c in txt if not unicodedata.combining(c)).lower()

def parse_tempo(texto):
    """'12:36', "12'36", '11.40', '11,40', '22' → segundos (float) ou None."""
    if texto is None:
        return None
    t = str(texto).strip().replace(",", ".").replace("”", "").replace('"', "").replace("''", "")
    if not t:
        return None
    m = re.match(r"^(\d+)\s*[:'m´`]\s*(\d{1,2}(?:\.\d+)?)\s*s?$", t)
    if m:
        return int(m.group(1)) * 60 + float(m.group(2))
    m = re.match(r"^(\d+(?:\.\d+)?)\s*s?$", t)
    return float(m.group(1)) if m else None

def texto_tempo(seg):
    seg = float(seg)
    return f"{seg:.2f}" if seg < 60 else f"{int(seg // 60)}:{seg % 60:05.2f}"

def tipo_registro(ex):
    """Força medida em segundos (prancha, isometria) vira 'isometria'."""
    t = ex.get("tipo") or "forca"
    if t == "forca" and not ex.get("reps_series"):
        n = sem_acento(ex.get("nome", ""))
        r = sem_acento(str(ex.get("reps", "")))
        if any(k in n for k in ("prancha", "isometr", "sustenta")) or re.search(r"\d+\s*(s|seg|segundos?)\b", r):
            return "isometria"
    return t

def parse_series(texto, em_segundos=False):
    """'8 7 6 5' → [8, 7, 6, 5]; em segundos aceita '45 40 1:05'. Retorna (lista, erro)."""
    t = (texto or "").strip()
    if not t:
        return [], None
    valores = []
    for x in [p for p in re.split(r"[\s;/,+\-]+", t) if p][:20]:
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

def campos_registro(ex, kp):
    """Campos de UM exercício. Retorna (resposta, erro) no mesmo formato do app do TAF."""
    tipo = tipo_registro(ex)
    resp = {"nome": ex["nome"], "tipo": tipo, "prova_id": ex.get("prova_id")}
    erro = None
    c1, c2 = st.columns(2)
    status = c1.segmented_control("Execução", list(STATUS_OPCOES), format_func=STATUS_OPCOES.get, key=f"tf_st_{kp}")
    sensacao = c2.segmented_control("Como foi", list(SENSACAO_OPCOES), format_func=SENSACAO_OPCOES.get,
                                    key=f"tf_se_{kp}")
    if tipo in ("forca", "isometria"):
        em_seg = tipo == "isometria"
        alvo = f" (alvo {ex.get('series')}x {ex.get('reps')})" if ex.get("reps") else ""
        txt = st.text_input(("Segundos de cada série" if em_seg else "Repetições de cada série") + alvo,
                            key=f"tf_rs_{kp}", placeholder="ex.: 45 40 35" if em_seg else "ex.: 8 7 6 5",
                            help="Separe as séries por espaço.")
        lista, err = parse_series(txt, em_segundos=em_seg)
        if err:
            erro = f"{ex['nome']}: {err}"
        elif lista:
            feitas = [x for x in lista if x > 0]
            if em_seg:
                resp.update({"seg_series": lista, "series_realizadas": len(feitas), "tempo_seg": max(lista)})
            else:
                resp.update({"reps_series": lista, "series_realizadas": len(feitas), "reps_realizadas": max(lista)})
        var = st.text_input("Variação/ajuste (opcional)", key=f"tf_va_{kp}",
                            placeholder="ex.: joelhos no chão, com elástico, pés no banco")
        if var.strip():
            resp["variacao"] = var.strip()
    elif tipo == "corrida":
        c1, c2, c3 = st.columns(3)
        dist = c1.number_input("Distância (m)", min_value=0, value=None, step=50, key=f"tf_dist_{kp}")
        mi = c2.number_input("Minutos", min_value=0, value=None, step=1, key=f"tf_min_{kp}")
        se = c3.number_input("Segundos", min_value=0, max_value=59, value=None, step=1, key=f"tf_seg_{kp}")
        tempo = (mi or 0) * 60 + (se or 0)
        resp.update({"distancia_m": dist, "tempo_seg": tempo or None})
        if dist and tempo:
            ritmo = tempo / (dist / 1000)
            st.caption(f"Ritmo médio: {int(ritmo // 60)}:{int(round(ritmo % 60)):02d} min/km")
    elif tipo == "tempo":
        resp["duracao_min"] = st.number_input("Duração realizada (min)", min_value=0, value=None, step=1,
                                              key=f"tf_dur_{kp}")
    elif tipo == "cronometrado":
        txt = st.text_input("Tempo (ex.: 12.35 ou 1:05)", key=f"tf_crono_{kp}")
        v = parse_tempo(txt)
        if txt.strip() and v is None:
            erro = f"{ex['nome']}: tempo inválido"
        resp["tempo_seg"] = v
    elif tipo == "distancia":
        resp["valor_m"] = st.number_input("Marca (m)", min_value=0.0, value=None, step=0.01, format="%.2f",
                                          key=f"tf_distm_{kp}")
    if status == "nao_fez":
        for k in CAMPOS_DE_DADOS + ("series_realizadas",):
            resp.pop(k, None)
    elif status is None and tem_dados(resp):
        status = "feito"
    if status:
        resp["status"] = status
    if sensacao:
        resp["sensacao"] = sensacao
    return resp, erro

def concluir_treino(repo, token, perfil, ciclo_id, treino_id, data_str, rpe, respostas, obs):
    """Relê o arquivo, confere que o treino ainda é o próximo pendente e grava. Retorna (ok, msg, semana_fechou)."""
    dados, sha, erro = ler_agora(repo, token, perfil)
    if erro:
        return False, erro, False
    plano = dados.get("plano_semanal") or {}
    treinos = plano.get("treinos") or []
    idx = next((i for i, t in enumerate(treinos) if not t.get("concluido")), -1)
    if plano.get("ciclo_id", 1) != ciclo_id or idx == -1 or treinos[idx].get("id", idx + 1) != treino_id:
        return False, ("o plano de treino mudou desde que a tela abriu (talvez pelo app do TAF). "
                       "Nada foi gravado. Toque em 🔄 Recarregar"), False
    t = treinos[idx]
    t["concluido"] = True
    t["data_conclusao"] = data_str
    dados.setdefault("historico_evolucoes", []).append({
        "data": data_str, "edital": dados.get("edital_ativo"), "cargo": dados.get("cargo_ativo"),
        "ciclo_id": plano.get("ciclo_id", 1), "treino": t.get("dia_nome"), "rpe": rpe,
        "exercicios_realizados": respostas, "obs": obs, "registrado_por": "app de estudos"})
    dados.pop("rascunho_treino", None)
    ok, erro = _gravar(repo, token, perfil, dados, sha, f"Treino de {perfil} registrado pelo app de estudos")
    if not ok:
        return False, erro, False
    ler.clear()
    return True, None, all(x.get("concluido") for x in treinos)


# ----------------------------------------------------------------------------- etapa 3: medidas e plano da semana
TIPOS_EXERCICIO = ["forca", "isometria", "corrida", "tempo", "cronometrado", "distancia"]
TIPOS_EXERCICIO_DESC = {
    "forca": "séries x repetições", "isometria": "sustentação em segundos por série (prancha, barra isométrica)",
    "corrida": "distância + tempo", "tempo": "duração livre (aquecimento, caminhada, mobilidade)",
    "cronometrado": "tempo cronometrado (ex.: shuttle run)", "distancia": "distância/marca em metros (ex.: salto)",
}

def medidas_ordenadas(medidas):
    return sorted([m for m in (medidas or []) if m.get("data")], key=lambda m: m["data"])

def medida_pendente(dados, hoje):
    ms = medidas_ordenadas((dados or {}).get("medidas"))
    if not ms:
        return True
    try:
        return (hoje - datetime.date.fromisoformat(ms[-1]["data"])).days >= 7
    except ValueError:
        return True

def form_medidas(repo, token, perfil, hoje, sufixo):
    with st.form(f"tf_form_med_{sufixo}", clear_on_submit=True):
        st.caption("Meça sempre no mesmo dia da semana, de manhã, antes de comer e depois de ir ao banheiro. "
                   "Preencha só o que você mediu.")
        data_m = st.date_input("Data da medição", value=hoje, max_value=hoje, format="DD/MM/YYYY", key=f"tf_md_{sufixo}")
        c1, c2, c3 = st.columns(3)
        peso = c1.number_input("Peso (kg)", min_value=30.0, max_value=250.0, value=None, step=0.1, format="%.1f",
                               key=f"tf_mp_{sufixo}")
        cintura = c2.number_input("Cintura (cm)", min_value=40.0, max_value=200.0, value=None, step=0.5, format="%.1f",
                                  key=f"tf_mc_{sufixo}",
                                  help="Fita métrica na altura do umbigo, sem apertar, ao final de uma expiração normal.")
        fc = c3.number_input("FC de repouso (bpm)", min_value=30, max_value=150, value=None, step=1, key=f"tf_mf_{sufixo}",
                             help="Ao acordar, ainda deitado: conte os batimentos no pulso por 60 segundos.")
        obs = st.text_input("Como foi a semana? (sono, dores, cansaço) — opcional", key=f"tf_mo_{sufixo}")
        if st.form_submit_button("💾 Salvar medidas", type="primary"):
            if peso is None and cintura is None and fc is None:
                st.warning("Preencha pelo menos uma medida.")
                return
            data_str = data_m.isoformat()

            def mudar(dados):
                lista = dados.get("medidas") or []
                nova = dict(next((m for m in lista if m.get("data") == data_str), {}))
                nova["data"] = data_str
                if peso is not None:
                    nova["peso_kg"] = round(float(peso), 1)
                if cintura is not None:
                    nova["cintura_cm"] = round(float(cintura), 1)
                if fc is not None:
                    nova["fc_repouso"] = int(fc)
                if obs.strip():
                    nova["obs"] = obs.strip()
                nova["registrado_em"] = datetime.datetime.now().isoformat(timespec="seconds")
                dados["medidas"] = medidas_ordenadas([m for m in lista if m.get("data") != data_str] + [nova])
                com_peso = [m for m in dados["medidas"] if m.get("peso_kg")]
                if com_peso:  # o peso mais recente passa a valer no perfil físico (a IA usa esse peso)
                    dados.setdefault("perfil_fisico", {})["peso_kg"] = com_peso[-1]["peso_kg"]
                return None

            ok, erro = atualizar(repo, token, perfil, mudar, f"Medidas de {perfil} (app de estudos)")
            if ok:
                st.session_state["tf_msg"] = "Medidas salvas!"
                st.rerun()
            else:
                st.error(f"NÃO foi salvo: {erro}.")

def aba_medidas(dados, repo, token, perfil, hoje):
    st.markdown("**Registrar as medidas da semana**")
    form_medidas(repo, token, perfil, hoje, "aba")
    ms = medidas_ordenadas(dados.get("medidas"))
    if ms:
        st.markdown("**Últimas medidas**")
        st.dataframe([{"Data": datetime.date.fromisoformat(m["data"]).strftime("%d/%m/%Y"),
                       "Peso (kg)": m.get("peso_kg"), "Cintura (cm)": m.get("cintura_cm"),
                       "FC repouso": m.get("fc_repouso"), "Obs.": m.get("obs", "")} for m in reversed(ms[-12:])],
                     hide_index=True, width="stretch")
        st.caption("Os gráficos de evolução entram na próxima etapa.")
    else:
        st.caption("Nenhuma medida registrada ainda.")

def aba_plano(dados, repo, token, perfil):
    plano = dados.get("plano_semanal") or {}
    treinos = plano.get("treinos") or []
    if not treinos:
        st.info("Ainda não há plano de treino. Monte o primeiro no app do TAF.")
        return
    st.info(f"Semana nº {plano.get('ciclo_id', 1)} | Criada em: {plano.get('criado_em') or '—'}")
    if plano.get("gerado_por_ia"):
        st.success(f"🤖 Treino gerado por IA para **{plano.get('cargo_base')}** ({plano.get('edital_base')})")
    else:
        st.caption("Este é o treino de adaptação padrão.")
    editar = st.toggle("✏️ Editar exercícios manualmente", key="tf_editar")
    provas = sorted({ex.get("prova_id") for t in treinos for ex in t.get("exercicios", []) if ex.get("prova_id")})
    for ti, t in enumerate(treinos):
        status = "✅ Concluído" if t.get("concluido") else "⏳ Pendente"
        with st.expander(f"{t.get('dia_nome', 'Treino')} — {status}", expanded=editar and not t.get("concluido")):
            if t.get("data_conclusao"):
                st.caption(f"Realizado em: {datetime.date.fromisoformat(t['data_conclusao']):%d/%m/%Y}")
            exs = t.get("exercicios", [])
            if not editar:
                st.dataframe([{"Exercício": e.get("nome", ""), "Séries": e.get("series", 1), "Reps/Tempo": str(e.get("reps", "")),
                               "Detalhes": e.get("detalhes", "")} for e in exs], hide_index=True, width="stretch")
                continue
            linhas = [{"nome": e.get("nome", ""), "series": int(e.get("series") or 1) if str(e.get("series") or 1).isdigit() else 1,
                       "reps": str(e.get("reps", "")), "detalhes": e.get("detalhes", "") or "",
                       "tipo": e.get("tipo") if e.get("tipo") in TIPOS_EXERCICIO else "forca",
                       "prova_id": e.get("prova_id") or ""} for e in exs]
            editado = st.data_editor(linhas, key=f"tf_ed_{plano.get('ciclo_id', 1)}_{ti}", num_rows="dynamic",
                                     hide_index=True, width="stretch", column_config={
                "nome": st.column_config.TextColumn("Exercício", required=True),
                "series": st.column_config.NumberColumn("Séries", min_value=1, step=1),
                "reps": st.column_config.TextColumn("Reps/Tempo"),
                "detalhes": st.column_config.TextColumn("Detalhes"),
                "tipo": st.column_config.SelectboxColumn("Tipo", options=TIPOS_EXERCICIO, required=True,
                                                         help="; ".join(f"{k}: {v}" for k, v in TIPOS_EXERCICIO_DESC.items())),
                "prova_id": st.column_config.SelectboxColumn("É prova do TAF?", options=[""] + provas),
            })
            if st.button("💾 Salvar este dia", key=f"tf_salvar_dia_{ti}"):
                novos = [{"nome": str(r["nome"]).strip(), "series": int(r["series"] or 1),
                          "reps": str(r["reps"] or ""), "detalhes": str(r["detalhes"] or ""),
                          "tipo": r["tipo"] if r["tipo"] in TIPOS_EXERCICIO else "forca",
                          "prova_id": r["prova_id"] or None}
                         for r in editado if str(r.get("nome") or "").strip()]
                if not novos:
                    st.error("O dia precisa ter pelo menos um exercício.")
                else:
                    ciclo, tid = plano.get("ciclo_id", 1), t.get("id", ti + 1)

                    def mudar(d):
                        p = d.get("plano_semanal") or {}
                        alvo = next((x for i, x in enumerate(p.get("treinos") or []) if x.get("id", i + 1) == tid), None)
                        if p.get("ciclo_id", 1) != ciclo or alvo is None:
                            return "o plano de treino mudou desde que a tela abriu. Toque em 🔄 Recarregar"
                        # mantém os campos que esta tela não mostra (ex.: detalhes extras vindos da IA)
                        antigos = {e.get("nome"): e for e in alvo.get("exercicios", [])}
                        alvo["exercicios"] = [{**antigos.get(n["nome"], {}), **n} for n in novos]
                        return None

                    ok, erro = atualizar(repo, token, perfil, mudar, f"Plano de {perfil} editado (app de estudos)")
                    if ok:
                        st.session_state["tf_msg"] = "Treino atualizado!"
                        st.rerun()
                    else:
                        st.error(f"NÃO foi salvo: {erro}.")
    anteriores = dados.get("ciclos_anteriores") or []
    if anteriores:
        with st.expander(f"🗂️ Semanas anteriores ({len(anteriores)})"):
            for c in reversed(anteriores):
                datas = ", ".join(x.get("data_conclusao") or "—" for x in c.get("treinos", []))
                st.markdown(f"- **Semana {c.get('ciclo_id')}** ({'IA' if c.get('gerado_por_ia') else 'padrão'}) — treinos em: {datas}")

# ----------------------------------------------------------------------------- página 🏃 Treino
def pagina_treino(repo, token, perfil, tipo_dia, hoje):
    st.header("🏃 Treino")
    c_a, c_b = st.columns([3, 1])
    c_a.caption(f"Perfil do TAF: **{perfil}**. Os dados ficam no mesmo arquivo do app do TAF: "
                "o que você salva aqui aparece lá, e vice-versa.")
    if c_b.button("🔄 Recarregar", key="tf_recarregar"):
        ler.clear()
        st.rerun()
    if st.session_state.get("tf_msg"):
        st.success(st.session_state.pop("tf_msg"))
    dados, erro = ler(repo, token, perfil)
    if erro:
        st.warning(f"Não consegui ler o treino: {erro}.")
        return
    aba_hoje, aba_plano_, aba_med = st.tabs(["🎯 Treino de hoje", "📅 Plano da semana", "⚖️ Medidas"])
    with aba_plano_:
        aba_plano(dados, repo, token, perfil)
    with aba_med:
        aba_medidas(dados, repo, token, perfil, hoje)
    with aba_hoje:
        if medida_pendente(dados, hoje):
            with st.expander("⚖️ Hora de registrar suas medidas da semana (peso, cintura, FC de repouso)"):
                form_medidas(repo, token, perfil, hoje, "hoje")
        r = resumo_do_dia(dados, tipo_dia, hoje)
        st.markdown(r["conselho"])
        if r["total"]:
            st.progress(r["feitos"] / r["total"],
                        text=f"Semana {r['semana']} do treino: {r['feitos']} de {r['total']} treinos feitos")
        for t in r["feito_hoje"]:
            st.success(f"✅ Feito hoje: {t.get('dia_nome', 'treino')}")
        p = r["pendente"]
        if not p:
            if r["total"]:
                st.info("🎉 Semana de treino concluída. Por enquanto, monte a próxima semana no app do TAF "
                        "(a etapa da IA traz isso para cá).")
            else:
                st.info("Ainda não há plano de treino. Monte o primeiro no app do TAF.")
            return
        treino_id = p.get("id", r["feitos"] + 1)
        ck = f"{r['semana']}_{treino_id}"
        st.subheader(f"📌 {p.get('dia_nome', 'Treino')}")
        if tipo_dia == "servico":
            st.caption("Hoje é dia de serviço. Se mesmo assim treinou, pode registrar abaixo.")
        st.caption("Em cada exercício: marque a execução, como foi e anote o resultado. Força: repetições de cada "
                   "série separadas por espaço (ex.: 8 7 6 5). Não fez? Marque ❌ Não fiz.")
        respostas, erros = [], []
        for i, ex in enumerate(p.get("exercicios", [])):
            with st.container(border=True):
                st.markdown(f"**{i + 1}. {ex.get('nome', '')}** — alvo: `{ex.get('series', 1)}x {ex.get('reps', '')}`")
                if ex.get("detalhes"):
                    st.caption(f"ℹ️ {ex['detalhes']}")
                resp, err = campos_registro(ex, f"{ck}_{i}")
                if err:
                    st.error(err)
                    erros.append(err)
                respostas.append(resp)
        st.markdown("### 📝 Finalizar o treino")
        data_exec = st.date_input("Data em que realizou este treino:", value=hoje, max_value=hoje,
                                  format="DD/MM/YYYY", key=f"tf_data_{ck}")
        rpe = st.slider("Esforço percebido geral (1 = muito leve, 10 = máximo):", 1, 10, 6, key=f"tf_rpe_{ck}")
        obs = st.text_area("Observações (dores, sensações, condições do dia):", key=f"tf_obs_{ck}")
        if st.button("💾 Salvar e concluir este treino", type="primary", width="stretch", key=f"tf_salvar_{ck}"):
            if erros:
                st.error("Corrija antes de salvar:\n\n- " + "\n- ".join(erros))
            elif not any(tem_dados(x) or x.get("status") for x in respostas):
                st.warning("Nada foi preenchido. Se não treinou algum exercício, marque **❌ Não fiz** nele — "
                           "assim o treino é concluído e a IA sabe o que ficou de fora.")
            else:
                with st.spinner("Salvando no arquivo do treino..."):
                    ok, msg, fechou = concluir_treino(repo, token, perfil, r["semana"], treino_id,
                                                      data_exec.isoformat(), rpe, respostas, obs)
                if ok:
                    st.session_state["tf_msg"] = (f"Treino de {data_exec:%d/%m/%Y} salvo! "
                                                  + ("Semana concluída: monte a próxima no app do TAF."
                                                     if fechou else "Próximo treino liberado."))
                    st.rerun()
                else:
                    st.error(f"NÃO foi salvo: {msg}.")
