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
import os
import re
import unicodedata

import pandas as pd
import plotly.express as px
import requests
import streamlit as st
import streamlit.components.v1 as components

import taf_base as B

# Cronômetro (o mesmo componente do app do TAF, copiado para componentes/cronometro_taf/index.html).
# Ele devolve o resultado para o app quando você toca em "Finalizar".
_crono = components.declare_component(
    "cronometro_taf", path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "componentes", "cronometro_taf"))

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

def campos_registro(ex, kp, ini=None, provas=(), r_crono=None):
    """Campos de UM exercício (mesma lógica do app do TAF). `ini` = registro já salvo (modo edição).
    Retorna (resposta, erro)."""
    ini = ini or {}
    r_crono = r_crono or {}
    tipo = tipo_registro(ini or ex)
    prova_id = ini.get("prova_id", ex.get("prova_id"))
    resp = {"nome": ex["nome"], "tipo": tipo, "prova_id": prova_id}
    erro = None
    if ini.get("tipo") == "simulado":  # só aparece ao editar um simulado salvo
        p = (next((x for x in list(provas) + B.PROVAS_CBMPE_2026 if x["id"] == prova_id), None)
             or {"tipo_medida": "repeticoes"})
        v0 = ini.get("valor")
        txt0 = "" if v0 is None else (texto_tempo(v0) if p.get("tipo_medida") == "tempo" else
                                      (f"{v0:g}" if isinstance(v0, (int, float)) else str(v0)))
        txt = st.text_input("Resultado", value=txt0, key=f"tf_sv_{kp}")
        v = B.parse_valor(p, txt)
        if txt.strip() and v is None:
            erro = f"{ex['nome']}: valor inválido"
        resp.update({"tipo": "simulado", "valor": v})
        return resp, erro
    c1, c2 = st.columns(2)
    status = c1.segmented_control("Execução", list(STATUS_OPCOES), format_func=STATUS_OPCOES.get,
                                  default=ini.get("status"), key=f"tf_st_{kp}")
    sensacao = c2.segmented_control("Como foi", list(SENSACAO_OPCOES), format_func=SENSACAO_OPCOES.get,
                                    default=ini.get("sensacao"), key=f"tf_se_{kp}")
    if tipo in ("forca", "isometria"):
        em_seg = tipo == "isometria"
        lista0 = ini.get("seg_series" if em_seg else "reps_series") or []
        txt0 = " ".join((f"{x:g}" if em_seg else str(x)) for x in lista0)
        alvo = f" (alvo {ex.get('series')}x {ex.get('reps')})" if ex.get("reps") else ""
        txt = st.text_input(("Segundos de cada série" if em_seg else "Repetições de cada série") + alvo, value=txt0,
                            key=f"tf_rs_{kp}", placeholder="ex.: 45 40 35" if em_seg else "ex.: 8 7 6 5",
                            help="Separe as séries por espaço.")
        if ini and not lista0 and (ini.get("series_realizadas") or ini.get("reps_realizadas")):
            st.caption(f"Registro antigo: {B.resumo_series(ini)}. Deixe o campo vazio para manter assim.")
        lista, err = parse_series(txt, em_segundos=em_seg)
        if err:
            erro = f"{ex['nome']}: {err}"
        elif lista:
            feitas = [x for x in lista if x > 0]
            if em_seg:
                resp.update({"seg_series": lista, "series_realizadas": len(feitas), "tempo_seg": max(lista)})
            else:
                resp.update({"reps_series": lista, "series_realizadas": len(feitas), "reps_realizadas": max(lista)})
        elif ini:  # registro antigo sem detalhe por série: mantém o que já tinha
            for k in ("series_realizadas", "reps_realizadas", "tempo_seg"):
                if ini.get(k) is not None:
                    resp[k] = ini[k]
        var = st.text_input("Variação/ajuste (opcional)", value=ini.get("variacao", ""), key=f"tf_va_{kp}",
                            placeholder="ex.: joelhos no chão, com elástico, pés no banco")
        if var.strip():
            resp["variacao"] = var.strip()
    elif tipo == "corrida":
        c1, c2, c3 = st.columns(3)
        t0 = ini.get("tempo_seg")
        dist = c1.number_input("Distância (m)", min_value=0, value=ini.get("distancia_m"), step=50, key=f"tf_dist_{kp}")
        mi = c2.number_input("Minutos", min_value=0, value=None if t0 is None else int(round(t0)) // 60, step=1,
                             key=f"tf_min_{kp}")
        se = c3.number_input("Segundos", min_value=0, max_value=59, value=None if t0 is None else int(round(t0)) % 60,
                             step=1, key=f"tf_seg_{kp}")
        tempo = (mi or 0) * 60 + (se or 0)
        resp.update({"distancia_m": dist, "tempo_seg": tempo or None})
        tiros = r_crono.get("tiros_seg") or ini.get("tiros_seg")
        if tiros:
            resp["tiros_seg"] = tiros
            resp["dist_tiro_m"] = r_crono.get("dist_tiro_m") or ini.get("dist_tiro_m")
            desc = r_crono.get("descansos_seg") or ini.get("descansos_seg")
            if desc:
                resp["descansos_seg"] = desc
            st.caption(f"⚡ {len(tiros)} tiros de {resp['dist_tiro_m']} m (só o tempo correndo): "
                       + " · ".join(B.fmt_tempo(v) for v in tiros))
        voltas = r_crono.get("voltas_seg") or ini.get("voltas_seg")
        if voltas:
            resp["voltas_seg"] = voltas
            resp["pista_m"] = r_crono.get("pista_m") or ini.get("pista_m")
            st.caption(f"🏁 {len(voltas)} voltas de {resp['pista_m']} m: " + " · ".join(B.fmt_tempo(v) for v in voltas))
        if dist and tempo:
            ritmo = tempo / (dist / 1000)
            st.caption(f"Ritmo médio: {int(ritmo // 60)}:{int(round(ritmo % 60)):02d} min/km")
    elif tipo == "tempo":
        resp["duracao_min"] = st.number_input("Duração realizada (min)", min_value=0, value=ini.get("duracao_min"),
                                              step=1, key=f"tf_dur_{kp}")
    elif tipo == "cronometrado":
        t0 = ini.get("tempo_seg")
        txt = st.text_input("Tempo (ex.: 12.35 ou 1:05)", value="" if t0 is None else texto_tempo(t0), key=f"tf_crono_{kp}")
        v = parse_tempo(txt)
        if txt.strip() and v is None:
            erro = f"{ex['nome']}: tempo inválido"
        resp["tempo_seg"] = v
        tent = r_crono.get("tentativas_seg") or ini.get("tentativas_seg")
        if tent and len(tent) > 1:
            resp["tentativas_seg"] = tent
    elif tipo == "distancia":
        resp["valor_m"] = st.number_input("Marca (m)", min_value=0.0, value=ini.get("valor_m"), step=0.01, format="%.2f",
                                          key=f"tf_distm_{kp}")
    if status == "nao_fez":
        for k in CAMPOS_DE_DADOS + ("series_realizadas", "voltas_seg", "pista_m", "tentativas_seg", "tiros_seg",
                                    "dist_tiro_m", "descansos_seg"):
            resp.pop(k, None)
    elif status is None and tem_dados(resp):
        status = "feito"
    if status:
        resp["status"] = status
    if sensacao:
        resp["sensacao"] = sensacao
    return resp, erro

def concluir_treino(repo, token, perfil, ciclo_id, treino_id, data_str, rpe, respostas, obs, ia=None, editais=None):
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
    fechou = all(x.get("concluido") for x in treinos)
    msg_ciclo = None
    if fechou:  # AUTOMAÇÃO (igual ao app do TAF): última sessão da semana → monta a próxima sozinho
        msg_ciclo = B.avancar_ciclo(dados, usar_ia=True, ia=ia, editais_globais=editais or {})
    ok, erro = _gravar(repo, token, perfil, dados, sha, f"Treino de {perfil} registrado pelo app de estudos")
    if not ok:
        return False, erro, False
    ler.clear()
    return True, msg_ciclo, fechou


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
        graficos_medidas(dados, repo, token, perfil)
    else:
        st.caption("Nenhuma medida registrada ainda.")

def aba_plano(dados, repo, token, perfil):
    plano = dados.get("plano_semanal") or {}
    treinos = plano.get("treinos") or []
    if not treinos:
        st.info("Ainda não há plano de treino. Comece pelo plano de adaptação na aba 🎯 Treino de hoje.")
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

# ----------------------------------------------------------------------------- etapa 4: evolução
CODE_REPO = "jeyverson107/taf-cbmpe"  # onde o app do TAF guarda o banco compartilhado de editais

@st.cache_data(ttl=600, show_spinner=False)
def editais_globais(token):
    """Banco de editais do app do TAF (editais_globais.json). Se não der para ler, usa o edital CBMPE 2026 embutido."""
    url = f"https://api.github.com/repos/{CODE_REPO}/contents/editais_globais.json"
    dados = {}
    for cab in (_cab(token), {"Accept": "application/vnd.github+json"}):
        try:
            r = requests.get(url, headers=cab, timeout=15)
            if r.status_code == 200:
                dados = json.loads(base64.b64decode(r.json()["content"]).decode("utf-8"))
                break
        except Exception:
            pass
    dados = dict(dados or {})
    if B.NOME_EDITAL_2026 not in dados:
        dados[B.NOME_EDITAL_2026] = json.loads(json.dumps(B.EDITAL_CBMPE_2026))
    return dados

def contexto(dados, token):
    """(provas_ativas, sexo, config) — igual ao app do TAF."""
    sexo = (dados.get("perfil_fisico") or {}).get("sexo")
    cfg = dict(dados.get("config_treino") or {})
    edital, cargo = dados.get("edital_ativo"), dados.get("cargo_ativo")
    periodo = B.PERIODO_TAF.get(edital)
    if periodo and not cfg.get("data_taf"):
        cfg["data_taf"] = periodo["inicio"]  # igual ao app do TAF: sem data, vale o 1º dia do período do edital
    provas = []
    if edital and cargo:
        entrada = B.normalizar_edital(editais_globais(token).get(edital, {}))
        if entrada.get("cargos", {}).get(cargo):
            provas = B.provas_do_usuario(entrada, sexo, cfg.get("incluir_natacao", False))
    return provas, sexo, cfg

def graficos_medidas(dados, repo, token, perfil):
    medidas = medidas_ordenadas(dados.get("medidas"))
    if not medidas:
        return
    df_m = pd.DataFrame(medidas).reindex(columns=["data", "peso_kg", "cintura_cm", "fc_repouso", "obs"])
    df_m["data"] = pd.to_datetime(df_m["data"])
    indicadores = [("peso_kg", "Peso", "kg", "off"), ("cintura_cm", "Cintura", "cm", "inverse"),
                   ("fc_repouso", "FC de repouso", "bpm", "inverse")]
    cols_m = st.columns(len(indicadores) + 1)
    for col, (campo, rotulo, un, cor) in zip(cols_m, indicadores):
        serie = df_m[["data", campo]].dropna()
        if serie.empty:
            col.metric(rotulo, "—")
            continue
        atual, primeiro = float(serie[campo].iloc[-1]), float(serie[campo].iloc[0])
        fmt_n = (lambda v: f"{v:.0f}") if campo == "fc_repouso" else (lambda v: f"{v:.1f}".replace(".", ","))
        delta = None if len(serie) < 2 else f"{fmt_n(atual - primeiro)} {un} desde o início"
        col.metric(rotulo, f"{fmt_n(atual)} {un}", delta, delta_color=cor)
    altura = (dados.get("perfil_fisico") or {}).get("altura_cm")
    pesos = df_m["peso_kg"].dropna()
    if altura and not pesos.empty:
        imc = float(pesos.iloc[-1]) / (float(altura) / 100) ** 2
        cols_m[-1].metric("IMC", f"{imc:.1f}".replace(".", ","),
                          help="Peso ÷ altura². É só uma referência geral: não diferencia músculo de gordura.")
    st.caption("Cintura e FC de repouso diminuindo costumam indicar melhora do condicionamento. FC de repouso bem "
               "acima do seu normal pode ser sinal de cansaço acumulado ou de que algo não vai bem.")
    for aba, (campo, rotulo, un, _) in zip(st.tabs([r for _, r, _, _ in indicadores]), indicadores):
        with aba:
            serie = df_m[["data", campo]].dropna()
            if serie.empty:
                st.info(f"Nenhum registro de {rotulo.lower()} ainda.")
            else:
                st.plotly_chart(B.eixo_datas(px.line(serie, x="data", y=campo, markers=True,
                                                     labels={campo: un, "data": "Data"}), serie["data"]),
                                width="stretch", key=f"tf_graf_{campo}")
    datas_m = [m["data"] for m in reversed(medidas)]
    c_d1, c_d2 = st.columns([3, 1])
    data_apagar = c_d1.selectbox("Apagar a medida do dia:", datas_m, key="tf_apagar_med_sel",
                                 format_func=lambda d: datetime.date.fromisoformat(d).strftime("%d/%m/%Y"))
    if c_d2.button("🗑️ Apagar", key="tf_apagar_med"):
        ok, erro = atualizar(repo, token, perfil, lambda d: d.update(
            medidas=[m for m in (d.get("medidas") or []) if m.get("data") != data_apagar]),
            f"Medida de {perfil} apagada (app de estudos)")
        if ok:
            st.session_state["tf_msg"] = "Medida apagada."
            st.rerun()
        st.error(f"NÃO foi apagada: {erro}.")

def _resultado_txt(ex, provas):
    if ex.get("status") == "nao_fez":
        return "não feito"
    if ex.get("valor") is not None and ex.get("prova_id"):
        p = next((x for x in list(provas) + B.PROVAS_CBMPE_2026 if x["id"] == ex["prova_id"]), {"tipo_medida": "repeticoes"})
        return B.fmt_valor(p, ex["valor"])
    if ex.get("tipo") == "corrida":
        return f"{ex.get('distancia_m') or '—'} m em {B.fmt_tempo(ex.get('tempo_seg'))}"
    if ex.get("tipo") == "tempo":
        return f"{ex.get('duracao_min') or '—'} min"
    if ex.get("tipo") == "cronometrado":
        return B.fmt_tempo(ex.get("tempo_seg"))
    if ex.get("tipo") == "distancia":
        return f"{ex.get('valor_m') or '—'} m"
    return B.resumo_series(ex)

def _mudar_registro(original, novo=None):
    """Função para atualizar(): acha o registro igual ao `original` no arquivo e troca (ou apaga, se novo=None)."""
    def mudar(d):
        hist = d.get("historico_evolucoes") or []
        k = next((i for i, h in enumerate(hist) if h == original), None)
        if k is None:
            return "esse registro mudou desde que a tela abriu (talvez pelo app do TAF). Toque em 🔄 Recarregar"
        if novo is None:
            del hist[k]
        else:
            hist[k] = novo
        return None
    return mudar

def aba_evolucao(dados, repo, token, perfil):
    provas, sexo, cfg = contexto(dados, token)
    nomes = {p["id"]: p["nome"] for p in provas}
    hist = dados.get("historico_evolucoes") or []
    ab_prov, ab_cor, ab_forca, ab_hist = st.tabs(["🎯 Provas", "🏃 Corrida", "💪 Força", "🔍 Histórico"])
    if not hist:
        ab_prov.info("Nenhum treino registrado ainda. Registre seus treinos para ver os gráficos!")
        return
    with ab_prov:
        if not provas:
            st.info("Ative um edital/cargo com índices cadastrados na aba 👤 Perfil e edital para comparar com as metas.")
        else:
            st.subheader("🎯 Você x Índices do Edital")
            df_prov = B.linhas_por_prova(hist, provas)
            if sexo not in ("Masculino", "Feminino"):
                st.caption("Informe seu sexo no Perfil Físico para comparar com o índice certo.")
            colunas = st.columns(min(3, len(provas)))
            for i, p in enumerate(provas):
                meta = B.meta_para(p, sexo)
                dados_p = df_prov[df_prov["prova_id"] == p["id"]] if not df_prov.empty else df_prov
                with colunas[i % len(colunas)]:
                    if dados_p.empty:
                        st.metric(p["nome"], "sem registro", help=f"Meta: {B.meta_texto(p, meta)}")
                    else:
                        melhor = dados_p["valor"].max() if p["melhor"] == "maior" else dados_p["valor"].min()
                        ok = B.atingiu(p, melhor, meta)
                        status = "✅ meta atingida" if ok else (f"meta {B.meta_texto(p, meta)}" if meta is not None else "")
                        st.metric(p["nome"], B.fmt_valor(p, melhor), status, delta_color="off")
            st.subheader("🧭 Prioridades e projeção")
            for k_a, a in enumerate(B.analise_provas(hist, provas, sexo, cfg.get("data_taf")), start=1):
                p = a["prova"]
                atual_txt = B.fmt_valor(p, a["atual"]) if a["atual"] is not None else "sem registro"
                dist_txt = ("✅ atingido" if a["gap"] is not None and a["gap"] <= 0 else
                            (f"faltam {a['gap'] * 100:.0f}%" if a["gap"] is not None else ""))
                st.markdown(f"**{k_a}. {p['nome']}** — {atual_txt} · índice {B.meta_texto(p, a['meta'])}"
                            + (f" · **{dist_txt}**" if dist_txt else "")
                            + (f"  \n{a['projecao']}" if a["atual"] is not None else ""))
            st.caption("A primeira da lista é a que está mais longe do índice — a IA dá mais atenção a ela na próxima "
                       "semana. A projeção é uma estimativa simples pela tendência dos seus registros, não uma garantia.")
            if not df_prov.empty:
                prova_sel = st.selectbox("Ver evolução da prova:",
                                         [p["id"] for p in provas if p["id"] in set(df_prov["prova_id"])],
                                         format_func=lambda x: nomes.get(x, x), key="tf_prova_sel")
                p = next(x for x in provas if x["id"] == prova_sel)
                d = df_prov[df_prov["prova_id"] == prova_sel].copy()
                d["data"] = pd.to_datetime(d["data"])
                d = d.sort_values("data")
                em_min = p["tipo_medida"] == "tempo" and d["valor"].max() >= 60
                y = d["valor"] / 60 if em_min else d["valor"]
                unidade = "min" if em_min else ("s" if p["tipo_medida"] == "tempo" else
                                                ("m" if p["tipo_medida"] == "distancia" else "reps"))
                fig = px.line(d.assign(y=y), x="data", y="y", markers=True, color="origem",
                              labels={"y": unidade, "data": "Data"}, title=p["nome"])
                meta = B.meta_para(p, sexo)
                if meta is not None:
                    fig.add_hline(y=meta / 60 if unidade == "min" else meta, line_dash="dash", line_color="green",
                                  annotation_text=f"Índice do edital ({B.meta_texto(p, meta)})")
                if p["melhor"] == "menor":
                    st.caption("Nesta prova, quanto **menor** o tempo, melhor.")
                st.plotly_chart(B.eixo_datas(fig, d["data"]), width="stretch", key="tf_graf_prova")
    alvo_2400 = next((B.meta_para(p, sexo) for p in provas if p["id"] == "corrida_2400m"), None)
    with ab_cor:
        corridas = [{"data": h["data"], "distancia_m": ex["distancia_m"], "tempo_seg": ex["tempo_seg"]}
                    for h in hist for ex in (h.get("exercicios_realizados") or [])
                    if ex.get("tipo") == "corrida" and ex.get("distancia_m") and ex.get("tempo_seg")]
        if not corridas:
            st.info("Nenhuma corrida com distância e tempo registrada ainda.")
        else:
            df_c = pd.DataFrame(corridas)
            df_c["data"] = pd.to_datetime(df_c["data"])
            df_c["ritmo"] = (df_c["tempo_seg"] / 60) / (df_c["distancia_m"] / 1000)
            st.subheader("⏱️ Ritmo das corridas (min/km) — quanto menor, melhor")
            fig_r = px.line(df_c.sort_values("data"), x="data", y="ritmo", markers=True, hover_data=["distancia_m"],
                            labels={"ritmo": "min/km", "data": "Data"})
            if alvo_2400:
                ritmo_alvo = (alvo_2400 / 60) / 2.4
                fig_r.add_hline(y=ritmo_alvo, line_dash="dash", line_color="green",
                                annotation_text=f"Ritmo da meta dos 2.400 m ({ritmo_alvo:.2f} min/km)")
            st.plotly_chart(B.eixo_datas(fig_r, df_c["data"]), width="stretch", key="tf_graf_ritmo")
        com_voltas = sorted([(h.get("data"), ex) for h in hist for ex in (h.get("exercicios_realizados") or [])
                             if ex.get("tipo") in ("corrida", "simulado") and (ex.get("voltas_seg") or ex.get("tiros_seg"))],
                            key=lambda x: str(x[0]), reverse=True)
        if com_voltas:
            st.subheader("🏁 Volta a volta e tiro a tiro")
            esc = st.selectbox("Corrida:", range(len(com_voltas)), key="tf_volta_sel",
                               format_func=lambda k: (f"{datetime.date.fromisoformat(com_voltas[k][0]):%d/%m/%Y} — "
                                                      f"{com_voltas[k][1].get('nome')} ({com_voltas[k][1].get('distancia_m') or '—'} m "
                                                      f"em {B.fmt_tempo(com_voltas[k][1].get('tempo_seg'))})"))
            ex_v = com_voltas[esc][1]
            e_tiro = bool(ex_v.get("tiros_seg"))
            pista_v = (ex_v.get("dist_tiro_m") if e_tiro else ex_v.get("pista_m")) or 400
            trechos = ex_v.get("tiros_seg") or ex_v.get("voltas_seg")
            df_v = pd.DataFrame({"volta": range(1, len(trechos) + 1), "seg": trechos})
            df_v["tempo"] = df_v["seg"].apply(B.fmt_tempo)
            fig_v = px.bar(df_v, x="volta", y="seg", text="tempo",
                           labels={"volta": f"{'Tiro' if e_tiro else 'Volta'} ({pista_v:.0f} m)", "seg": "segundos"})
            if alvo_2400:
                volta_meta = alvo_2400 / 2400 * pista_v
                fig_v.add_hline(y=volta_meta, line_dash="dash", line_color="green",
                                annotation_text=f"Volta no ritmo da meta ({B.fmt_tempo(volta_meta)})")
            st.plotly_chart(fig_v, width="stretch", key="tf_graf_voltas")
            st.caption("Tiros: compare semana a semana se estão ficando mais rápidos (o descanso não entra na conta)."
                       if e_tiro else "Voltas parecidas entre si = ritmo bem distribuído. Se as últimas ficam muito mais "
                                      "lentas, a saída provavelmente foi rápida demais.")
    with ab_forca:
        linhas_f = []
        for h in hist:
            for ex in h.get("exercicios_realizados") or []:
                if ex.get("tipo") not in ("forca", "isometria") or ex.get("status") == "nao_fez":
                    continue
                if ex.get("seg_series"):
                    melhor, total, un = max(ex["seg_series"]), sum(ex["seg_series"]), "segundos"
                elif ex.get("reps_series"):
                    melhor, total, un = max(ex["reps_series"]), sum(ex["reps_series"]), "repetições"
                elif ex.get("reps_realizadas"):
                    melhor, total, un = ex["reps_realizadas"], None, "repetições"
                else:
                    continue
                nome_base = re.sub(r"\s*\(.*?\)", "", ex.get("nome", "")).strip() or ex.get("nome", "")
                linhas_f.append({"data": h.get("data"), "exercicio": nome_base, "Melhor série": melhor, "Total": total,
                                 "un": un, "detalhe": B.resumo_series(ex), "execução": B.etiquetas_execucao(ex) or "—"})
        if not linhas_f:
            st.info("Nenhum exercício de força registrado com repetições ainda.")
        else:
            st.subheader("💪 Evolução nos exercícios de força")
            df_f = pd.DataFrame(linhas_f)
            df_f["data"] = pd.to_datetime(df_f["data"])
            ex_sel = st.selectbox("Exercício:", df_f["exercicio"].value_counts().index.tolist(), key="tf_forca_sel",
                                  format_func=lambda n: f"{n} ({int((df_f['exercicio'] == n).sum())} registro(s))")
            d_f = df_f[df_f["exercicio"] == ex_sel].sort_values("data")
            colunas_y = ["Melhor série"] + (["Total"] if d_f["Total"].notna().any() else [])
            longo = d_f.melt(id_vars=["data", "detalhe", "execução"], value_vars=colunas_y,
                             var_name="medida", value_name="valor").dropna(subset=["valor"])
            fig_f = px.line(longo, x="data", y="valor", color="medida", markers=True,
                            hover_data={"detalhe": True, "execução": True},
                            labels={"valor": d_f["un"].iloc[-1], "data": "Data", "medida": ""})
            st.plotly_chart(B.eixo_datas(fig_f, longo["data"]), width="stretch", key="tf_graf_forca")
            st.caption("**Melhor série** mostra sua força máxima; **Total** (soma das séries) mostra a resistência.")
    with ab_hist:
        df_rpe = pd.DataFrame([{"data": h["data"], "rpe": h.get("rpe")} for h in hist if h.get("rpe")])
        if not df_rpe.empty:
            df_rpe["data"] = pd.to_datetime(df_rpe["data"])
            st.subheader("😮‍💨 Esforço percebido por treino")
            st.caption("Esforço sempre em 9–10 é sinal de que a carga está alta demais para esta fase.")
            fig_rpe = px.bar(df_rpe.sort_values("data"), x="data", y="rpe", labels={"rpe": "Esforço (1-10)", "data": "Data"})
            st.plotly_chart(B.eixo_datas(fig_rpe, df_rpe["data"]), width="stretch", key="tf_graf_rpe")
        st.subheader("🔍 Histórico detalhado")
        for i in sorted(range(len(hist)), key=lambda i: str(hist[i].get("data")), reverse=True):
            item = hist[i]
            editando = st.session_state.get("tf_edit_hist") == i
            try:
                data_rot = datetime.date.fromisoformat(str(item.get("data"))).strftime("%d/%m/%Y")
            except ValueError:
                data_rot = str(item.get("data"))
            with st.expander(f"{data_rot} — {item.get('treino', '')}", expanded=editando):
                if editando:
                    with st.form(f"tf_form_ed_{i}"):
                        st.markdown("**✏️ Editando registro**")
                        try:
                            data0 = datetime.date.fromisoformat(str(item.get("data")))
                        except ValueError:
                            data0 = datetime.date.today()
                        nova_data = st.date_input("Data", value=data0, format="DD/MM/YYYY", key=f"tf_ed_data_{i}")
                        novo_rpe = item.get("rpe")
                        if item.get("tipo_registro") != "simulado":
                            novo_rpe = st.slider("Esforço percebido geral", 1, 10, int(item.get("rpe") or 6), key=f"tf_ed_rpe_{i}")
                        novos, erros_ed = [], []
                        geridos = set(CAMPOS_DE_DADOS) | {"series_realizadas", "status", "sensacao", "variacao", "voltas_seg",
                                                          "pista_m", "tentativas_seg", "tiros_seg", "dist_tiro_m", "descansos_seg"}
                        for j, ex in enumerate(item.get("exercicios_realizados") or []):
                            st.markdown(f"**{ex.get('nome', 'Exercício')}**")
                            resp, err = campos_registro({"nome": ex.get("nome", "Exercício")}, f"ed{i}_{j}", ini=ex, provas=provas)
                            novos.append({**{k: v for k, v in ex.items() if k not in geridos}, **resp})
                            if err:
                                erros_ed.append(err)
                        nova_obs = st.text_area("Observações", value=item.get("obs") or "", key=f"tf_ed_obs_{i}")
                        c_s, c_c = st.columns(2)
                        salvar_ed = c_s.form_submit_button("💾 Salvar alterações", type="primary")
                        cancelar_ed = c_c.form_submit_button("↩️ Cancelar")
                    if cancelar_ed:
                        st.session_state.pop("tf_edit_hist", None)
                        st.rerun()
                    if salvar_ed:
                        if erros_ed:
                            st.error("Corrija antes de salvar:\n\n- " + "\n- ".join(erros_ed))
                        else:
                            novo = {**item, "data": nova_data.isoformat(), "rpe": novo_rpe, "exercicios_realizados": novos,
                                    "obs": nova_obs, "editado_em": datetime.datetime.now().isoformat(timespec="seconds")}
                            ok, erro = atualizar(repo, token, perfil, _mudar_registro(item, novo),
                                                 f"Registro de {perfil} editado (app de estudos)")
                            if ok:
                                st.session_state.pop("tf_edit_hist", None)
                                st.session_state["tf_msg"] = "Registro atualizado."
                                st.rerun()
                            st.error(f"NÃO foi salvo: {erro}.")
                    continue
                if item.get("rpe"):
                    st.caption(f"Esforço: {item['rpe']}/10")
                linhas_ex = [{"Exercício": ex.get("nome"), "Resultado": _resultado_txt(ex, provas),
                              "Execução": B.etiquetas_execucao(ex) or "—"} for ex in (item.get("exercicios_realizados") or [])]
                if linhas_ex:
                    df_ex_h = pd.DataFrame(linhas_ex)
                    if (df_ex_h["Execução"] == "—").all():
                        df_ex_h = df_ex_h.drop(columns=["Execução"])
                    st.dataframe(df_ex_h, hide_index=True, width="stretch")
                if item.get("obs"):
                    st.caption(f"📝 {item['obs']}")
                chave = f"tf_conf_del_{i}"
                if not st.session_state.get(chave):
                    c_e, c_d = st.columns(2)
                    if c_e.button("✏️ Editar", key=f"tf_edit_btn_{i}"):
                        st.session_state["tf_edit_hist"] = i
                        st.rerun()
                    if c_d.button("🗑️ Apagar este registro", key=f"tf_del_{i}"):
                        st.session_state[chave] = True
                        st.rerun()
                else:
                    st.warning("Apagar este registro? Não dá para desfazer.")
                    c_s, c_n = st.columns(2)
                    if c_s.button("✅ Sim, apagar", key=f"tf_sim_del_{i}"):
                        st.session_state[chave] = False
                        ok, erro = atualizar(repo, token, perfil, _mudar_registro(item),
                                             f"Registro de {perfil} apagado (app de estudos)")
                        if ok:
                            st.session_state["tf_msg"] = "Registro apagado."
                            st.rerun()
                        st.error(f"NÃO foi apagado: {erro}.")
                    if c_n.button("↩️ Cancelar", key=f"tf_nao_del_{i}"):
                        st.session_state[chave] = False
                        st.rerun()


# ----------------------------------------------------------------------------- cronômetros (iguais aos do app do TAF)
def rascunho(dados, ck):
    r = (dados or {}).get("rascunho_treino")
    if not isinstance(r, dict) or r.get("ck") != ck:
        r = {"ck": ck, "resultados": {}, "ids": []}
    return r

def preencher_formulario(ck, i, tipo, res, forcar):
    """Coloca o resultado do cronômetro nos campos do formulário de registro."""
    def setar(k, v):
        if forcar or k not in st.session_state:
            st.session_state[k] = v
    if tipo == "forca" and res.get("reps_tentativas"):
        setar(f"tf_rs_{ck}_{i}", " ".join(str(x) for x in res["reps_tentativas"]))
        return
    t = res.get("tempo_seg")
    if not t:
        return
    if tipo == "corrida":
        setar(f"tf_dist_{ck}_{i}", int(res["distancia_m"]) if res.get("distancia_m") else None)
        mi, se = divmod(int(round(t)), 60)
        setar(f"tf_min_{ck}_{i}", mi)
        setar(f"tf_seg_{ck}_{i}", se)
    elif tipo == "cronometrado":
        setar(f"tf_crono_{ck}_{i}", texto_tempo(t))
    elif tipo == "tempo":
        setar(f"tf_dur_{ck}_{i}", max(1, int(round(t / 60))))
    elif tipo == "isometria":
        setar(f"tf_rs_{ck}_{i}", " ".join(f"{round(x):d}" for x in (res.get("tentativas_seg") or [t])))

def _guardar_no_rascunho(repo, token, perfil, ck, i, res, abdominal):
    """Grava o resultado do cronômetro no rascunho do treino (o mesmo do app do TAF), sem repetir o mesmo resultado."""
    final = {}

    def mudar(d):
        r = rascunho(d, ck)
        if res["id"] in r["ids"]:
            final.update((r["resultados"].get(str(i)) or {}))
            return None
        r["ids"] = (r["ids"] + [res["id"]])[-30:]
        novo = dict(res)
        anterior = r["resultados"].get(str(i)) or {}
        if abdominal and res.get("reps") is not None:
            novo["reps_tentativas"] = (anterior.get("reps_tentativas") or []) + [int(res["reps"])]
            novo["tempos_tentativas"] = (anterior.get("tempos_tentativas") or []) + [res.get("tempo_seg")]
            r["resultados"][str(i)] = novo
        elif not abdominal and res.get("tempo_seg"):
            novo["tentativas_seg"] = (anterior.get("tentativas_seg") or []) + [res["tempo_seg"]]
            r["resultados"][str(i)] = novo
        d["rascunho_treino"] = r
        final.update(r["resultados"].get(str(i)) or {})
        return None

    ok, erro = atualizar(repo, token, perfil, mudar, f"Cronômetro do treino de {perfil} (app de estudos)")
    return ok, erro, final

def cronometro_do_exercicio(ck, i, ex, rasc, perfil, meta_abd, repo, token):
    tipo = tipo_registro(ex)
    abd = B.eh_abdominal(ex)
    if abd:
        res = _crono(chave=f"taf_crono_abd_{perfil}_{ck}_{i}", modo="abdominal", titulo="⏱️ Abdominal cronometrado",
                     usuario=perfil, duracao=60, meta=meta_abd, confirmados=rasc["ids"][-30:],
                     key=f"tf_cronoabd_{ck}_{i}", default=None)
    else:
        modo = ("tiros" if B.eh_tiros(ex) else "voltas") if tipo == "corrida" else "simples"
        try:
            qtd = int(ex.get("series") or 0)
        except (TypeError, ValueError):
            qtd = 0
        res = _crono(chave=f"taf_crono_ex_{perfil}_{ck}_{i}", modo=modo,
                     titulo={"voltas": "🏃 Cronômetro de voltas", "tiros": "⚡ Cronômetro de tiros"}.get(
                         modo, "⏱️ Cronômetro deste exercício"),
                     usuario=perfil, pista=400, alvo=B.alvo_corrida(ex) if modo == "voltas" else None,
                     dist_tiro=B.distancia_do_tiro(ex) if modo == "tiros" else None,
                     qtd=qtd if modo == "tiros" and qtd > 1 else None, confirmados=rasc["ids"][-30:],
                     key=f"tf_cronoex_{ck}_{i}", default=None)
    if isinstance(res, dict) and res.get("id") and res["id"] not in rasc["ids"]:
        ok, erro, final = _guardar_no_rascunho(repo, token, perfil, ck, i, res, abd)
        if ok:
            preencher_formulario(ck, i, "forca" if abd else tipo, final, forcar=True)
            st.session_state["tf_msg"] = ("Série do abdominal anotada no formulário abaixo." if abd
                                          else "Resultado do cronômetro registrado no formulário abaixo.")
            st.rerun()
        st.error(f"O resultado do cronômetro NÃO foi guardado: {erro}.")
    r = rasc["resultados"].get(str(i)) or {}
    if abd and r.get("reps_tentativas"):
        partes = [f"{rp} em {B.fmt_tempo(tp)}" if tp else str(rp)
                  for rp, tp in zip(r["reps_tentativas"], r.get("tempos_tentativas") or [None] * len(r["reps_tentativas"]))]
        st.caption("Séries de hoje: " + " · ".join(partes) + " — já estão no campo de repetições abaixo.")
    elif not abd and tipo in ("cronometrado", "tempo") and len(r.get("tentativas_seg") or []) > 1:
        st.caption("Tentativas de hoje: " + " · ".join(B.fmt_tempo(x) for x in r["tentativas_seg"])
                   + " — o formulário ficou com a última; ajuste se quiser outra.")

def cronometro_livre(usuario):
    chave = json.dumps("taf_crono_" + (usuario or "anonimo"))
    st.iframe("""
<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#31333F">
  <div style="font-weight:600;font-size:17px;margin-bottom:4px">⏱️ Cronômetro do treino</div>
  <div id="t" style="font-size:46px;font-weight:700;font-variant-numeric:tabular-nums;letter-spacing:1px">00:00</div>
  <div id="st" style="font-size:13px;color:#666;margin:2px 0 8px"></div>
  <div style="display:flex;gap:6px;flex-wrap:wrap">
    <button id="b1" class="b p">▶️ Iniciar</button>
    <button id="b2" class="b">🏁 Volta</button>
    <button id="b3" class="b">🔄 Zerar</button>
  </div>
  <div id="v" style="font-size:14px;margin-top:8px;max-height:110px;overflow:auto"></div>
</div>
<style>
 .b{font-size:16px;padding:9px 14px;border-radius:8px;border:1px solid #ccc;background:#fff;cursor:pointer}
 .p{background:#ff4b4b;color:#fff;border-color:#ff4b4b}
</style>
<script>
const K = %s;
let s;
function ler(){ try { s = JSON.parse(localStorage.getItem(K)) || null; } catch(e) { s = null; }
                if (!s) s = {inicio: null, acum: 0, voltas: []}; }
function gravar(){ try { localStorage.setItem(K, JSON.stringify(s)); } catch(e) {} }
const total = () => s.acum + (s.inicio ? Date.now() - s.inicio : 0);
const p = n => String(n).padStart(2, "0");
function fmt(ms){ const t = Math.floor(ms/1000), h = Math.floor(t/3600), m = Math.floor(t%%3600/60), x = t%%60;
                  return (h ? h + ":" + p(m) : p(m)) + ":" + p(x); }
function desenha(){
  const ms = total();
  document.getElementById("t").textContent = fmt(ms);
  const b1 = document.getElementById("b1");
  b1.textContent = s.inicio ? "⏸️ Pausar" : (ms > 0 ? "▶️ Continuar" : "▶️ Iniciar");
  document.getElementById("st").textContent = s.inicio
    ? "Contando — pode apagar a tela ou guardar o celular: o tempo continua."
    : (ms > 0 ? "Pausado. Anote o tempo no formulário abaixo (" + Math.floor(ms/60000) + " min " + Math.floor(ms/1000)%%60 + " s)." : "Toque em Iniciar quando começar.");
  document.getElementById("v").innerHTML = s.voltas.map((v, i) =>
    "🏁 Volta " + (i+1) + ": <b>" + fmt(v - (i ? s.voltas[i-1] : 0)) + "</b> <span style='color:#888'>(total " + fmt(v) + ")</span>"
  ).reverse().join("<br>");
}
document.getElementById("b1").onclick = () => { ler();
  if (s.inicio) { s.acum += Date.now() - s.inicio; s.inicio = null; } else { s.inicio = Date.now(); }
  gravar(); desenha(); };
document.getElementById("b2").onclick = () => { ler(); if (total() > 0) { s.voltas.push(total()); gravar(); desenha(); } };
document.getElementById("b3").onclick = () => { ler();
  if (total() === 0 || confirm("Zerar o cronômetro?")) { s = {inicio: null, acum: 0, voltas: []}; gravar(); desenha(); } };
ler(); desenha();
setInterval(() => { ler(); desenha(); }, 500);
document.addEventListener("visibilitychange", () => { ler(); desenha(); });
</script>""" % chave, height=270)  # st.iframe: substitui components.html (descontinuado)

# ----------------------------------------------------------------------------- etapa 5: simulado e IA
def _novo_simulado(hoje):
    return {"id": datetime.datetime.now().strftime("%Y%m%d%H%M%S"), "inicio": hoje.isoformat(), "resultados": {}, "ids": []}

def _salvar_sim(repo, token, perfil, sim_id, mudar_sim, msg):
    """Aplica mudar_sim(sim) no simulado em andamento do arquivo (o mesmo id) e grava."""
    def mudar(d):
        s = d.get("simulado_andamento")
        if not isinstance(s, dict) or s.get("id") != sim_id:
            return "o simulado mudou desde que a tela abriu (talvez pelo app do TAF). Toque em 🔄 Recarregar"
        return mudar_sim(d, s)
    return atualizar(repo, token, perfil, mudar, msg)

def bloco_simulado_status(dados, provas, cfg, repo, token, perfil, hoje):
    """Aviso de quando fazer o simulado e botões para começar (topo do Treino de hoje)."""
    if not provas or isinstance(dados.get("simulado_andamento"), dict):
        return
    st_sim = B.status_simulado(dados.get("historico_evolucoes"), cfg, hoje)

    def comecar():
        def mudar(d):
            if isinstance(d.get("simulado_andamento"), dict):
                return None  # já tem um em andamento (aberto pelo outro app): só mostra
            d["simulado_andamento"] = _novo_simulado(hoje)
            return None
        ok, erro = atualizar(repo, token, perfil, mudar, f"Simulado de {perfil} iniciado (app de estudos)")
        if ok:
            st.rerun()
        st.error(f"NÃO foi iniciado: {erro}.")

    if st_sim["situacao"] == "hoje":
        st.success(st_sim["msg"])
        if st.button("🏁 Começar o simulado agora", type="primary", key="tf_sim_comecar"):
            comecar()
    elif st_sim["situacao"] in ("pendente", "perto_prova"):
        st.info(f"🏁 {st_sim['msg']}")
    with st.expander("🏁 Simulado do TAF"):
        st.caption(st_sim["msg"])
        st.caption("O app avisa sozinho quando for um bom dia. Você também pode começar agora ou usar este modo para "
                   "anotar um simulado que já fez (a data é escolhida no final).")
        if st.button("🏁 Começar simulado", key="tf_sim_manual"):
            comecar()

def secao_simulado(sim, provas, sexo, repo, token, perfil, hoje):
    """Simulado guiado: todas as provas num dia só, na ordem do edital (mesmo formato do app do TAF)."""
    sim.setdefault("resultados", {})
    sid = sim.get("id")
    st.subheader("🏁 Simulado do TAF em andamento")
    st.caption("Tudo num dia só, na ordem do edital, com a corrida de 2.400 m por último. Sugestão (não é regra do "
               "edital): aqueça por 10 min antes e descanse uns 5 min entre as provas. Faça como no dia da prova.")
    for n, p in enumerate(B.provas_na_ordem_do_simulado(provas), start=1):
        pid = p["id"]
        meta = B.meta_para(p, sexo)
        res = sim["resultados"].get(pid) or {}
        tent = res.get("tentativas") or []
        melhor = res.get("valor")
        n_tent = 2 if int(p.get("tentativas") or 1) >= 2 else 1
        with st.container(border=True):
            feito = f" — **{B.fmt_valor(p, melhor)}**" if melhor is not None else ""
            st.markdown(f"**{n}. {p['nome']}** · índice: `{B.meta_texto(p, meta)}`{feito}")
            if melhor is not None:
                st.caption(B._distancia_meta(p, melhor, meta))
            if p.get("observacao"):
                st.caption(f"📏 Como é na prova: {p['observacao']}")
            if n_tent == 2:
                st.caption("Na prova são 2 tentativas, com no mínimo 5 min entre elas; vale a melhor.")
            ids = sim.get("ids") or []
            r_c = None
            if p.get("tipo_medida") == "tempo":
                modo = "voltas" if pid == "corrida_2400m" else "simples"
                r_c = _crono(chave=f"taf_sim_{perfil}_{sid}_{pid}", modo=modo,
                             titulo="🏃 Cronômetro de voltas" if modo == "voltas" else "⏱️ Cronômetro",
                             usuario=perfil, pista=400, alvo=2400 if modo == "voltas" else None,
                             confirmados=ids[-30:], key=f"tf_simcomp_{sid}_{pid}", default=None)
            elif pid == "flexao_abdominal":
                r_c = _crono(chave=f"taf_sim_{perfil}_{sid}_{pid}", modo="abdominal", titulo="⏱️ Abdominal – 1 minuto",
                             usuario=perfil, duracao=60, meta=meta, confirmados=ids[-30:],
                             key=f"tf_simcomp_{sid}_{pid}", default=None)
            if isinstance(r_c, dict) and r_c.get("id") and r_c["id"] not in ids:
                def mudar_crono(d, s_, p=p, pid=pid, r_c=r_c, n_tent=n_tent):
                    s_.setdefault("resultados", {})
                    s_["ids"] = s_.get("ids") or []
                    if r_c["id"] in s_["ids"]:
                        return None
                    s_["ids"] = (s_["ids"] + [r_c["id"]])[-30:]
                    if pid == "flexao_abdominal":
                        if r_c.get("reps") is not None:
                            s_["resultados"][pid] = {"tentativas": [int(r_c["reps"])], "valor": int(r_c["reps"])}
                    elif r_c.get("tempo_seg"):
                        t_ant = (s_["resultados"].get(pid) or {}).get("tentativas") or []
                        novas = (t_ant + [r_c["tempo_seg"]])[-n_tent:] if n_tent == 2 else [r_c["tempo_seg"]]
                        novo = {"tentativas": novas, "valor": B._melhor(p, novas)}
                        if r_c.get("voltas_seg"):
                            novo.update({"voltas_seg": r_c["voltas_seg"], "pista_m": r_c.get("pista_m"),
                                         "distancia_m": r_c.get("distancia_m")})
                        s_["resultados"][pid] = novo
                    return None
                ok, erro = _salvar_sim(repo, token, perfil, sid, mudar_crono, f"Simulado de {perfil}: cronômetro")
                if ok:
                    for k in range(n_tent):
                        st.session_state.pop(f"tf_simtxt_{sid}_{pid}_{k}", None)  # o campo mostra o valor novo
                    st.session_state["tf_msg"] = f"{p['nome']}: resultado anotado."
                    st.rerun()
                st.error(f"O resultado NÃO foi anotado: {erro}.")
            with st.form(f"tf_form_sim_{sid}_{pid}"):
                dica = {"tempo": "tempo, ex.: 12:50 ou 11.80", "distancia": "metros, ex.: 1,65"}.get(p.get("tipo_medida"),
                                                                                                    "repetições")
                cols = st.columns(n_tent)
                txts = [cols[k].text_input(f"{k + 1}ª tentativa ({dica})" if n_tent == 2 else f"Resultado ({dica})",
                                           value=B._texto_valor(p, tent[k]) if k < len(tent) else "",
                                           key=f"tf_simtxt_{sid}_{pid}_{k}") for k in range(n_tent)]
                if st.form_submit_button("💾 Anotar resultado"):
                    vals = [B.parse_valor(p, t) for t in txts]
                    invalidos = [t for t, v in zip(txts, vals) if t.strip() and v is None]
                    if invalidos:
                        st.error(f"Valor inválido: {', '.join(invalidos)}")
                    else:
                        validos = [v for v in vals if v is not None]

                        def mudar_sim(d, s, pid=pid, p=p, validos=validos):
                            s.setdefault("resultados", {})
                            if validos:
                                s["resultados"][pid] = {**(s["resultados"].get(pid) or {}), "tentativas": validos,
                                                        "valor": B._melhor(p, validos)}
                            else:
                                s["resultados"].pop(pid, None)
                            return None

                        ok, erro = _salvar_sim(repo, token, perfil, sid, mudar_sim, f"Simulado de {perfil}: resultado anotado")
                        if ok:
                            st.rerun()
                        st.error(f"NÃO foi anotado: {erro}.")
    feitos = {pid: r for pid, r in sim["resultados"].items() if r.get("valor") is not None}
    st.markdown(f"**{len(feitos)} de {len(provas)} provas anotadas.**")
    with st.form(f"tf_form_fim_sim_{sid}"):
        data_sim = st.date_input("Data do simulado", value=B._data(sim.get("inicio")) or hoje, max_value=hoje,
                                 format="DD/MM/YYYY")
        obs_sim = st.text_area("Observações (como se sentiu, clima, piso da pista...)")
        c_f, c_d = st.columns(2)
        finalizar = c_f.form_submit_button("✅ Finalizar simulado", type="primary")
        descartar = c_d.form_submit_button("🗑️ Descartar simulado")
    if descartar:
        st.session_state["tf_conf_descartar"] = True
    if st.session_state.get("tf_conf_descartar"):
        st.warning("Descartar este simulado? Os resultados anotados serão perdidos.")
        c_s, c_n = st.columns(2)
        if c_s.button("✅ Sim, descartar", key="tf_sim_desc_sim"):
            st.session_state.pop("tf_conf_descartar", None)
            ok, erro = _salvar_sim(repo, token, perfil, sid, lambda d, s: d.pop("simulado_andamento", None) and None,
                                   f"Simulado de {perfil} descartado")
            if ok:
                st.rerun()
            st.error(f"NÃO foi descartado: {erro}.")
        if c_n.button("↩️ Continuar o simulado", key="tf_sim_desc_nao"):
            st.session_state.pop("tf_conf_descartar", None)
            st.rerun()
    if finalizar:
        if not feitos:
            st.warning("Anote o resultado de pelo menos uma prova antes de finalizar.")
            return
        resumo = []

        def mudar_fim(d, s):
            resumo.clear()
            fe = {pid: r for pid, r in (s.get("resultados") or {}).items() if r.get("valor") is not None}
            exs = []
            for p in B.provas_na_ordem_do_simulado(provas):
                r = fe.get(p["id"])
                if not r:
                    continue
                ex = {"nome": p["nome"], "tipo": "simulado", "prova_id": p["id"], "valor": r["valor"]}
                for k in ("tentativas", "voltas_seg", "pista_m", "distancia_m"):
                    if r.get(k):
                        ex[k] = r[k]
                exs.append(ex)
                meta = B.meta_para(p, sexo)
                resumo.append({"Prova": p["nome"], "Resultado": B.fmt_valor(p, r["valor"]), "Índice": B.meta_texto(p, meta),
                               "Situação": B._distancia_meta(p, r["valor"], meta) or "—"})
            d.setdefault("historico_evolucoes", []).append({
                "data": data_sim.isoformat(), "edital": d.get("edital_ativo"), "cargo": d.get("cargo_ativo"),
                "treino": "Simulado TAF", "ciclo_id": (d.get("plano_semanal") or {}).get("ciclo_id", 1),
                "tipo_registro": "simulado", "rpe": None, "exercicios_realizados": exs, "obs": obs_sim,
                "registrado_por": "app de estudos"})
            d.pop("simulado_andamento", None)
            return None

        ok, erro = _salvar_sim(repo, token, perfil, sid, mudar_fim, f"Simulado de {perfil} finalizado (app de estudos)")
        if ok:
            st.session_state["tf_resultado_sim"] = resumo
            st.rerun()
        st.error(f"NÃO foi salvo: {erro}.")

def botoes_nova_semana(repo, token, perfil, ia, token_editais):
    """Semana concluída: montar a próxima (IA, com progressão) ou repetir — igual ao app do TAF."""
    st.success("🎉 Você concluiu todos os treinos desta semana!")
    c_a, c_b = st.columns(2)
    for col, usar_ia, rot, k in ((c_a, True, "⚡ Montar próxima semana com progressão", "tf_prox_ia"),
                                 (c_b, False, "🔁 Repetir esta semana", "tf_prox_rep")):
        if col.button(rot, type="primary" if usar_ia else "secondary", key=k):
            msg = {}

            def mudar(d, usar_ia=usar_ia):
                ts = (d.get("plano_semanal") or {}).get("treinos") or []
                if not ts or not all(t.get("concluido") for t in ts):
                    return "a semana já foi trocada (talvez pelo app do TAF). Toque em 🔄 Recarregar"
                msg["t"] = B.avancar_ciclo(d, usar_ia=usar_ia, ia=ia, editais_globais=editais_globais(token_editais))
                return None

            with st.spinner("Montando a próxima semana..." if usar_ia else "Criando a próxima semana..."):
                ok, erro = atualizar(repo, token, perfil, mudar, f"Nova semana de treino de {perfil} (app de estudos)")
            if ok:
                st.session_state["tf_msg"] = msg.get("t", "Nova semana criada.")
                st.rerun()
            st.error(f"NÃO foi criada: {erro}.")

def aba_ia(dados, provas, sexo, cfg, repo, token, perfil, ia):
    # 25/12/2026 (pedido do usuário): caixa de escrever no TOPO, só a última conversa à vista e as antigas fechadas.
    st.subheader("💬 Pergunte à IA")
    st.caption("Dúvidas sobre o treino, técnica das provas ou o edital. O chat só orienta — ele **não altera** seu plano "
               "(para mudar exercícios, use ✏️ Editar no 📅 Plano da semana).")
    perfil_f = dados.get("perfil_fisico") or {}
    ctx = B.contexto_ia_disponivel(dados, editais_globais(token))
    chat = list(dados.get("chat_ia") or [])
    pergunta = st.chat_input("Ex: Como melhorar minha técnica na flexão abdominal?", key="tf_chat")
    if pergunta:
        partes = []
        if ctx:
            partes.append(f"Concurso: {ctx[0]}, cargo {ctx[1]}.")
            partes.append(B.descrever_provas_para_ia(provas, sexo))
        partes.append(B.descrever_perfil_fisico(perfil_f))
        partes.append(B.descrever_medidas(dados.get("medidas")))
        partes.append("Plano atual: " + "; ".join(f"{t['dia_nome']}: " + ", ".join(e["nome"] for e in t["exercicios"])
                                                  for t in (dados.get("plano_semanal") or {}).get("treinos", [])))
        partes.append(f"Registros recentes:\n{B.resumo_ciclo_para_ia(dados.get('historico_evolucoes', []), None)}")
        conversa = "\n".join(f"{m['role']}: {m['content']}" for m in chat[-6:])
        try:
            if ia is None:
                raise RuntimeError("a chave GEMINI_API_KEY não está configurada nos Secrets")
            with st.spinner("A IA está respondendo..."):
                resposta = ia(
                    "Você é um preparador físico especialista em TAF de concursos militares. Responda em português do "
                    "Brasil, de forma objetiva e segura. Você NÃO consegue alterar o plano do aluno: se sugerir mudanças, "
                    "diga que ele pode editá-las no 'Plano da semana'. Não invente índices de edital: use apenas os "
                    "informados. O abdominal da prova do CBMPE NÃO é o remador: é a flexão abdominal com braços cruzados "
                    "no peito e pés seguros pelo avaliador (item 14.11).\n\n" + "\n".join(partes)
                    + f"\n\nConversa recente:\n{conversa}\n\nPergunta do aluno: {pergunta}")
        except Exception as e:
            resposta = f"⚠️ Não consegui consultar a IA agora ({e}). Nada foi alterado no seu treino."
        par = [{"role": "user", "content": pergunta}, {"role": "assistant", "content": resposta}]
        chat = chat + par

        def mudar(d):
            d["chat_ia"] = ((d.get("chat_ia") or []) + par)[-40:]
            return None
        ok, erro = atualizar(repo, token, perfil, mudar, f"Chat do TAF de {perfil} (app de estudos)")
        if not ok:
            st.warning(f"A resposta apareceu, mas a conversa não foi guardada: {erro}.")
    # última pergunta e resposta à vista; o resto fica guardado, fechado
    corte = max(0, len(chat) - 2) if len(chat) >= 2 and chat[-2]["role"] == "user" else max(0, len(chat) - 1)
    for m in chat[corte:]:
        with st.chat_message(m["role"]):
            st.write(m["content"])
    antigas = chat[:corte]
    if antigas:
        with st.expander(f"🗂️ Conversas anteriores ({sum(1 for m in antigas if m['role'] == 'user')} pergunta(s))"):
            for m in reversed(antigas):
                st.markdown(("**Você:** " if m["role"] == "user" else "**IA:** ") + m["content"])
            if st.button("🧹 Apagar as conversas anteriores", key="tf_chat_limpar"):
                manter = chat[corte:]
                ok, erro = atualizar(repo, token, perfil, lambda d: d.update(chat_ia=manter),
                                     f"Chat do TAF de {perfil} limpo")
                if ok:
                    st.rerun()
                st.error(f"NÃO foram apagadas: {erro}.")
    st.markdown("---")
    with st.expander("🎯 Gerar treino personalizado com IA (substitui a semana atual)"):
        perfil_f = dados.get("perfil_fisico") or {}
        ctx = B.contexto_ia_disponivel(dados, editais_globais(token))
        if not B.perfil_fisico_completo(perfil_f):
            st.warning("Preencha seu **Perfil Físico** na aba 👤 Perfil e edital antes de gerar um treino.")
        elif not ctx:
            st.info("Você ainda não tem um edital/cargo ativo. Defina na aba 👤 Perfil e edital.")
        else:
            edital, cargo, descricao, _ = ctx
            st.caption(f"Baseado em: **{edital}**, cargo **{cargo}** · {cfg.get('dias_por_semana', 3)} dias/semana · "
                       f"natação {'incluída' if cfg.get('incluir_natacao') else 'fora do plano'}")
            st.caption(B.descrever_perfil_fisico(perfil_f))
            with st.expander("Ver as exigências usadas como base"):
                st.markdown(B.descrever_provas_para_ia(provas, sexo))
            st.caption("⚠️ Treino gerado por IA — não substitui avaliação médica ou de educador físico.")
            st.caption("Gerar aqui **substitui** a semana atual (a semana em andamento continua com o mesmo número).")
            if st.button("⚡ Gerar Meu Treino Personalizado Agora", type="primary", key="tf_gerar_ia"):
                if ia is None:
                    st.error("GEMINI_API_KEY não configurada nos Secrets — não é possível gerar o treino.")
                else:
                    ciclo = (dados.get("plano_semanal") or {}).get("ciclo_id", 1)
                    with st.spinner("Montando um plano específico para o seu edital e seu perfil..."):
                        plano_novo, erro = B.gerar_treino_personalizado(
                            edital, cargo, descricao, provas, perfil_f, cfg, dados.get("historico_evolucoes", []), ciclo,
                            ciclo_resumo=ciclo, medidas=dados.get("medidas"), ia=ia)
                    if erro:
                        st.error(f"Não consegui gerar o treino: {erro}")
                    else:
                        def mudar(d):
                            if (d.get("plano_semanal") or {}).get("ciclo_id", 1) != ciclo:
                                return "a semana mudou enquanto a IA trabalhava. Toque em 🔄 Recarregar e gere de novo"
                            d["plano_semanal"] = plano_novo
                            return None
                        ok, erro = atualizar(repo, token, perfil, mudar, f"Treino de {perfil} gerado pela IA (app de estudos)")
                        if ok:
                            st.session_state["tf_msg"] = "Novo treino gerado e salvo!"
                            st.rerun()
                        st.error(f"NÃO foi salvo: {erro}.")

# ----------------------------------------------------------------------------- etapa 6: perfil, preferências e editais
def _gravar_editais(token, mudar, mensagem):
    """Relê o banco de editais (compartilhado por todos os perfis), aplica `mudar(editais)` e grava. Até 2 tentativas."""
    url = f"https://api.github.com/repos/{CODE_REPO}/contents/editais_globais.json"
    erro = None
    for _ in range(2):
        try:
            r = requests.get(url, headers=_cab(token), timeout=15)
        except Exception as e:
            return False, f"falha de rede ao ler os editais ({e})"
        if r.status_code == 200:
            sha = r.json()["sha"]
            atuais = json.loads(base64.b64decode(r.json()["content"]).decode("utf-8")) or {}
        elif r.status_code == 404:
            sha, atuais = None, {}
        else:
            return False, f"erro {r.status_code} ao ler os editais"
        if B.NOME_EDITAL_2026 not in atuais:
            atuais[B.NOME_EDITAL_2026] = json.loads(json.dumps(B.EDITAL_CBMPE_2026))
        erro = mudar(atuais)
        if erro:
            return False, erro
        corpo = {"message": mensagem,
                 "content": base64.b64encode(json.dumps(atuais, ensure_ascii=False, indent=2).encode("utf-8")).decode()}
        if sha:
            corpo["sha"] = sha
        try:
            w = requests.put(url, headers=_cab(token), json=corpo, timeout=20)
        except Exception as e:
            return False, f"falha de rede ao salvar os editais ({e})"
        if w.status_code in (200, 201):
            editais_globais.clear()
            return True, None
        if w.status_code not in (409, 422):
            if w.status_code in (401, 403, 404):
                return False, ("o token do app de estudos não tem permissão para gravar os editais no repositório "
                               "taf-cbmpe. Edite os editais pelo app do TAF, ou peça ao Claude para ajustar o token")
            return False, f"erro {w.status_code} ao salvar os editais"
        erro = "os editais mudaram enquanto você editava. Toque em 🔄 Recarregar"
    return False, erro

def aba_perfil(dados, repo, token, perfil, ia):
    st.caption("Estas informações alimentam a IA e os índices do edital. Ficam no mesmo arquivo do app do TAF.")
    # ---- perfil físico ----
    pa = dados.get("perfil_fisico") or {}
    ok_perfil = B.perfil_fisico_completo(pa)
    with st.expander("👤 Meu Perfil Físico", expanded=not ok_perfil):
        if not ok_perfil:
            st.warning("Preencha para a IA conseguir montar um treino adequado ao seu nível.")
        st.caption("Estas informações não substituem uma avaliação médica. Consulte um profissional antes de iniciar "
                   "qualquer programa de exercícios. O edital exige atestado de cardiologista para o TAF.")
        with st.form("tf_form_perfil"):
            idade = st.number_input("Idade", min_value=14, max_value=90, value=int(pa.get("idade") or 25))
            op_sexo = ["Prefiro não informar", "Masculino", "Feminino"]
            sexo = st.selectbox("Sexo (o edital tem índices diferentes por sexo)", op_sexo,
                                index=op_sexo.index(pa["sexo"]) if pa.get("sexo") in op_sexo else 0)
            c1, c2 = st.columns(2)
            altura_cm = c1.number_input("Altura (cm)", min_value=100.0, max_value=230.0,
                                        value=float(pa.get("altura_cm") or 170.0), step=1.0)
            peso_kg = c2.number_input("Peso (kg)", min_value=30.0, max_value=250.0, value=float(pa.get("peso_kg") or 75.0),
                                      step=0.5)
            op_nivel = ["Sedentário(a) — não pratico exercícios", "Iniciante — comecei a treinar há pouco tempo",
                        "Intermediário(a) — treino com regularidade", "Avançado(a) — treino pesado/frequente"]
            nivel = st.selectbox("Nível de atividade física atual", op_nivel,
                                 index=op_nivel.index(pa["nivel_atividade"]) if pa.get("nivel_atividade") in op_nivel else 0)
            corre = st.checkbox("Já consigo correr sem parar por pelo menos alguns minutos", value=pa.get("pratica_corrida", False))
            c3, c4 = st.columns(2)
            cm = c3.number_input("Se sim, ~quantos metros", min_value=0, value=int(pa.get("corrida_atual_distancia_m") or 0), step=100)
            cmin = c4.number_input("Em ~quantos minutos", min_value=0, value=int((pa.get("corrida_atual_tempo_seg") or 0) // 60), step=1)
            restr = st.text_area("Lesões, dores ou restrições médicas (opcional, mas importante)", value=pa.get("restricoes_saude", ""))
            if st.form_submit_button("💾 Salvar Perfil Físico"):
                novo = {"idade": idade, "sexo": sexo, "altura_cm": altura_cm, "peso_kg": peso_kg, "nivel_atividade": nivel,
                        "pratica_corrida": corre, "corrida_atual_distancia_m": cm or None,
                        "corrida_atual_tempo_seg": (cmin * 60) if cmin else None, "restricoes_saude": restr.strip(),
                        "atualizado_em": datetime.datetime.now().isoformat(timespec="seconds")}
                ok, erro = atualizar(repo, token, perfil, lambda d: d.update(perfil_fisico=novo),
                                     f"Perfil físico de {perfil} (app de estudos)")
                if ok:
                    st.session_state["tf_msg"] = "Perfil físico salvo!"
                    st.rerun()
                st.error(f"NÃO foi salvo: {erro}.")
    # ---- preferências ----
    cfg = dict(dados.get("config_treino") or {"dias_por_semana": 3, "incluir_natacao": False, "data_taf": None, "observacoes": ""})
    periodo = B.PERIODO_TAF.get(dados.get("edital_ativo"))
    if periodo and not cfg.get("data_taf"):
        cfg["data_taf"] = periodo["inicio"]  # igual ao app do TAF: sem data, vale o 1º dia do período do edital
    with st.expander("⚙️ Preferências de Treino"):
        with st.form("tf_form_cfg"):
            dias = st.slider("Dias de treino por semana", 2, 6, int(cfg.get("dias_por_semana", 3)))
            nat = st.checkbox("Incluir natação no plano", value=bool(cfg.get("incluir_natacao", False)),
                              help="Deixe desligado enquanto não tiver acesso a piscina. Ligue quando puder treinar natação.")
            tem_data = st.checkbox("Já sei a data do TAF", value=bool(cfg.get("data_taf")))
            d0 = datetime.date.fromisoformat(cfg["data_taf"]) if cfg.get("data_taf") else datetime.date.today() + datetime.timedelta(days=180)
            data_taf = st.date_input("Data do TAF", value=d0, format="DD/MM/YYYY")
            if periodo:
                ini_p, fim_p = (datetime.date.fromisoformat(periodo[k]) for k in ("inicio", "fim"))
                st.caption(f"Pelo cronograma do edital (Anexo I), o TAF será entre {ini_p:%d/%m/%Y} e {fim_p:%d/%m/%Y}. "
                           f"O app usa o 1º dia ({ini_p:%d/%m/%Y}) — mude só se sair a sua convocação com outra data.")
            obs = st.text_area("Observações para a IA (ex.: horários, onde treina, equipamentos)", value=cfg.get("observacoes", ""))
            if st.form_submit_button("💾 Salvar Preferências"):
                novo = {"dias_por_semana": dias, "incluir_natacao": nat, "data_taf": data_taf.isoformat() if tem_data else None,
                        "observacoes": obs.strip()}
                ok, erro = atualizar(repo, token, perfil, lambda d: d.update(config_treino=novo),
                                     f"Preferências de treino de {perfil} (app de estudos)")
                if ok:
                    st.session_state["tf_msg"] = "Preferências salvas! Elas valem a partir do próximo treino gerado."
                    st.rerun()
                st.error(f"NÃO foi salvo: {erro}.")
    # ---- editais e cargos ----
    st.subheader("📄 Editais & Cargos")
    eg = editais_globais(token)
    lista = list(eg.keys())
    padrao = lista.index(dados["edital_ativo"]) if dados.get("edital_ativo") in lista else (
        lista.index(B.NOME_EDITAL_2026) if B.NOME_EDITAL_2026 in lista else 0)
    edital_sel = st.selectbox("Escolha o Edital/Concurso:", lista, index=padrao, key="tf_edital_sel")
    entrada = B.normalizar_edital(eg[edital_sel])
    meta_ed = entrada["_meta"]
    cargos = list(entrada["cargos"].keys())
    if not cargos:
        st.warning("Este edital não tem cargos cadastrados.")
    else:
        idx_c = cargos.index(dados["cargo_ativo"]) if dados.get("cargo_ativo") in cargos else 0
        cargo_sel = st.selectbox("Escolha o Cargo:", cargos, index=idx_c, key="tf_cargo_sel")
        st.markdown(f"**📌 TAF para {cargo_sel} ({edital_sel})**")
        st.info(entrada["cargos"][cargo_sel])
        if edital_sel == B.NOME_EDITAL_2026:
            with st.expander("⚠️ Regras do edital que mais eliminam candidatos"):
                for r in B.REGRAS_IMPORTANTES_2026:
                    st.markdown(f"- {r}")
        rodape = f"📥 Cadastrado por **{meta_ed.get('criado_por', 'desconhecido')}**"
        if meta_ed.get("criado_em"):
            rodape += f" em {meta_ed['criado_em']}"
        if meta_ed.get("atualizado_em"):
            rodape += f" · Última atualização por **{meta_ed.get('atualizado_por')}** em {meta_ed['atualizado_em']}"
        if meta_ed.get("arquivo_origem"):
            rodape += f" · Fonte: {meta_ed['arquivo_origem']}"
        st.caption(rodape)
        if dados.get("edital_ativo") == edital_sel and dados.get("cargo_ativo") == cargo_sel:
            st.success("✅ Este é o seu cargo ativo.")
        elif st.button("🚀 Definir como Meu Cargo Ativo", type="primary", key="tf_ativar_cargo"):
            ok, erro = atualizar(repo, token, perfil, lambda d: d.update(edital_ativo=edital_sel, cargo_ativo=cargo_sel),
                                 f"Cargo ativo de {perfil} (app de estudos)")
            if ok:
                st.session_state["tf_msg"] = f"Cargo '{cargo_sel}' ({edital_sel}) ativado!"
                st.rerun()
            st.error(f"NÃO foi salvo: {erro}.")
    # provas e índices
    provas_ed = entrada.get("provas", [])
    st.markdown(f"**📏 Provas e índices — {edital_sel}**")
    st.caption("Tempos no formato 12:36 ou 11.40 (segundos); distâncias em metros (1,70). Confira sempre no edital oficial.")
    def _txt(p, v):
        return "" if v is None else (B.fmt_tempo(v) if p.get("tipo_medida") == "tempo" else str(v))
    linhas = [{"nome": p.get("nome"), "sexo": p.get("sexo", "ambos"), "tipo_medida": p.get("tipo_medida", "repeticoes"),
               "melhor": p.get("melhor", "maior"), "meta_masc": _txt(p, p.get("meta_masc")), "meta_fem": _txt(p, p.get("meta_fem")),
               "natacao": bool(p.get("natacao")), "observacao": p.get("observacao", ""), "id": p.get("id")} for p in provas_ed]
    if not st.toggle("✏️ Editar provas/índices deste edital", key="tf_editar_provas"):
        if not linhas:
            st.info("Nenhuma prova cadastrada para este edital. Ative a edição para cadastrar.")
        else:
            st.dataframe([{"Prova": l["nome"], "Sexo": l["sexo"], "Índice masc.": l["meta_masc"], "Índice fem.": l["meta_fem"],
                           "Regras": l["observacao"]} for l in linhas], hide_index=True, width="stretch")
    else:
        st.warning("Atenção: o banco de editais é compartilhado por todos os perfis do app do TAF.")
        editado = st.data_editor(linhas, key=f"tf_ed_provas_{edital_sel}", num_rows="dynamic", hide_index=True,
                                 width="stretch", column_config={
            "nome": st.column_config.TextColumn("Prova", required=True),
            "sexo": st.column_config.SelectboxColumn("Vale para", options=["ambos", "M", "F"], required=True),
            "tipo_medida": st.column_config.SelectboxColumn("Medida", options=["repeticoes", "tempo", "distancia"], required=True),
            "melhor": st.column_config.SelectboxColumn("Melhor quando", options=["maior", "menor"], required=True),
            "meta_masc": st.column_config.TextColumn("Índice masc."), "meta_fem": st.column_config.TextColumn("Índice fem."),
            "natacao": st.column_config.CheckboxColumn("É natação?"),
            "observacao": st.column_config.TextColumn("Regras/observações"), "id": None})
        if st.button("💾 Salvar provas deste edital", key="tf_salvar_provas"):
            novas, erros, usados = [], [], set()
            for r in editado:
                nome = str(r.get("nome") or "").strip()
                if not nome:
                    continue
                base_p = {"tipo_medida": r["tipo_medida"]}
                tm_, tf_ = str(r.get("meta_masc") or "").strip(), str(r.get("meta_fem") or "").strip()
                mm = B.parse_valor(base_p, tm_) if tm_ else None
                mf = B.parse_valor(base_p, tf_) if tf_ else None
                if tm_ and mm is None:
                    erros.append(f"{nome}: índice masculino inválido")
                if tf_ and mf is None:
                    erros.append(f"{nome}: índice feminino inválido")
                pid = r["id"] if isinstance(r.get("id"), str) and r["id"] else B.slug(nome)
                while pid in usados:
                    pid += "_2"
                usados.add(pid)
                antigo = next((p for p in provas_ed if p.get("id") == pid), {})
                novas.append({**antigo, "id": pid, "nome": nome, "sexo": r["sexo"], "tipo_medida": r["tipo_medida"],
                              "melhor": r["melhor"], "meta_masc": mm, "meta_fem": mf, "natacao": bool(r.get("natacao")),
                              "observacao": str(r.get("observacao") or "")})
            if erros:
                st.error("Corrija antes de salvar: " + "; ".join(erros))
            else:
                def mudar(eds):
                    ent = B.normalizar_edital(eds.get(edital_sel, {}))
                    ent["provas"] = novas
                    ent["_meta"]["atualizado_por"] = perfil
                    ent["_meta"]["atualizado_em"] = datetime.datetime.now().isoformat(timespec="seconds")
                    eds[edital_sel] = ent
                    return None
                ok, erro = _gravar_editais(token, mudar, "Atualiza repositório global de editais")
                if ok:
                    st.session_state["tf_msg"] = "Provas salvas!"
                    st.rerun()
                st.error(f"NÃO foi salvo: {erro}.")
    # excluir edital
    chave = f"tf_conf_exc_{edital_sel}"
    if not st.session_state.get(chave):
        if st.button(f"🗑️ Excluir '{edital_sel}'", key="tf_exc_edital"):
            st.session_state[chave] = True
            st.rerun()
    else:
        st.warning(f"Excluir **{edital_sel}** para TODOS os usuários do app do TAF?")
        c_s, c_n = st.columns(2)
        if c_s.button("✅ Sim", key="tf_exc_sim"):
            st.session_state[chave] = False
            ok, erro = _gravar_editais(token, lambda eds: eds.pop(edital_sel, None) and None,
                                       "Atualiza repositório global de editais")
            if ok:
                st.rerun()
            st.error(f"NÃO foi excluído: {erro}.")
        if c_n.button("↩️ Não", key="tf_exc_nao"):
            st.session_state[chave] = False
            st.rerun()
    # cadastrar por PDF
    with st.expander("➕ Cadastrar/substituir edital a partir do PDF"):
        nome_ed = st.text_input("Nome/Sigla do Concurso (ex: PCPE 2027):", value="", key="tf_novo_ed").strip().upper()
        pdf = st.file_uploader("PDF do edital:", type=["pdf"], key="tf_pdf_ed")
        if nome_ed and nome_ed in eg:
            st.warning(f"Já existe '{nome_ed}'. Processar vai SUBSTITUIR cargos e provas dele.")
        if pdf and not ia:
            st.error("GEMINI_API_KEY não configurada — não é possível ler o PDF.")
        if pdf and nome_ed and ia and st.button("🔍 Processar Edital", key="tf_proc_ed"):
            with st.spinner("Lendo o PDF inteiro e extraindo o TAF..."):
                try:
                    import pypdf
                    texto = "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(pdf).pages)
                    prompt = f"""
                    Analise o edital a seguir e extraia o Teste/Exame de Aptidão Física (TAF).
                    Retorne ESTRITAMENTE um JSON válido no formato:
                    {{
                      "cargos": {{"Nome do cargo": "Resumo do TAF para este cargo, citando o item do edital"}},
                      "provas": [
                        {{"nome": "Corrida de 2.400 m", "sexo": "ambos", "tipo_medida": "tempo", "melhor": "menor",
                          "meta_masc": 756, "meta_fem": 889, "natacao": false, "observacao": "regras principais e item"}}
                      ]
                    }}
                    Regras: "sexo" é "ambos", "M" ou "F" (use M/F quando a prova só existir para um sexo);
                    "tipo_medida" é "repeticoes", "tempo" (valores em SEGUNDOS) ou "distancia" (valores em METROS);
                    "melhor" é "maior" ou "menor". Copie os índices EXATAMENTE como estão no edital;
                    se um índice não constar, use null. Não invente nada.

                    Texto do Edital:
                    {texto[:400000]}
                    """
                    est = B._extrair_json(ia(prompt))
                    cargos_m = est.get("cargos") or {}
                    provas_ia = [{"id": B.slug(p["nome"]), "nome": p["nome"],
                                  "sexo": p.get("sexo") if p.get("sexo") in ("ambos", "M", "F") else "ambos",
                                  "tipo_medida": p.get("tipo_medida") if p.get("tipo_medida") in ("repeticoes", "tempo", "distancia") else "repeticoes",
                                  "melhor": p.get("melhor") if p.get("melhor") in ("maior", "menor") else "maior",
                                  "meta_masc": p.get("meta_masc"), "meta_fem": p.get("meta_fem"),
                                  "natacao": bool(p.get("natacao")), "observacao": p.get("observacao", "")}
                                 for p in (est.get("provas") or []) if p.get("nome")]
                    if not cargos_m:
                        st.error("A IA não encontrou cargos neste edital. Verifique se o PDF tem texto selecionável.")
                    else:
                        agora = datetime.datetime.now().isoformat(timespec="seconds")

                        def mudar(eds):
                            ex = eds.get(nome_ed)
                            meta_n = B.normalizar_edital(ex)["_meta"] if ex else {"criado_por": perfil, "criado_em": agora}
                            meta_n.update({"atualizado_por": perfil, "atualizado_em": agora, "arquivo_origem": pdf.name})
                            eds[nome_ed] = {"_meta": meta_n, "cargos": cargos_m, "provas": provas_ia}
                            return None
                        ok, erro = _gravar_editais(token, mudar, "Atualiza repositório global de editais")
                        if ok:
                            st.session_state["tf_msg"] = (f"Edital '{nome_ed}' salvo! Confira os índices extraídos pela IA "
                                                          "na tabela de provas.")
                            st.rerun()
                        st.error(f"NÃO foi salvo: {erro}.")
                except json.JSONDecodeError:
                    st.error("A IA não retornou um JSON válido. Tente novamente ou verifique se o PDF tem texto selecionável.")
                except Exception as e:
                    st.error(f"Erro ao processar o edital: {e}")

# ----------------------------------------------------------------------------- página 🏃 Treino
def pagina_treino(repo, token, perfil, tipo_dia, hoje, ia=None):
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
    provas, sexo, cfg = contexto(dados, token)
    aba_hoje, aba_plano_, aba_ia_, aba_evo, aba_med, aba_perf = st.tabs(
        ["🎯 Treino de hoje", "📅 Plano da semana", "🤖 IA", "📊 Evolução", "⚖️ Medidas", "👤 Perfil e edital"])
    with aba_perf:
        aba_perfil(dados, repo, token, perfil, ia)
    with aba_ia_:
        aba_ia(dados, provas, sexo, cfg, repo, token, perfil, ia)
    with aba_evo:
        aba_evolucao(dados, repo, token, perfil)
    with aba_plano_:
        aba_plano(dados, repo, token, perfil)
    with aba_med:
        aba_medidas(dados, repo, token, perfil, hoje)
    with aba_hoje:
        if st.session_state.get("tf_resultado_sim"):
            st.success("🏁 Simulado salvo! Veja como você está em relação aos índices:")
            st.dataframe(st.session_state.pop("tf_resultado_sim"), hide_index=True, width="stretch")
            st.caption("A evolução de cada prova aparece em 📊 Evolução.")
        sim = dados.get("simulado_andamento")
        if provas and isinstance(sim, dict):
            secao_simulado(sim, provas, sexo, repo, token, perfil, hoje)
            st.markdown("---")
        else:
            bloco_simulado_status(dados, provas, cfg, repo, token, perfil, hoje)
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
                botoes_nova_semana(repo, token, perfil, ia, token)
            else:
                st.info("Ainda não há plano de treino. Comece pelo plano de adaptação (3 treinos leves) ou gere um "
                        "treino na aba 🤖 IA.")
                if st.button("▶️ Começar com o plano de adaptação", key="tf_plano_padrao"):
                    def mudar(d):
                        if (d.get("plano_semanal") or {}).get("treinos"):
                            return None
                        d["plano_semanal"] = B.plano_padrao()
                        return None
                    ok, erro = atualizar(repo, token, perfil, mudar, f"Plano inicial de {perfil} (app de estudos)")
                    if ok:
                        st.rerun()
                    st.error(f"NÃO foi criado: {erro}.")
            return
        treino_id = p.get("id", r["feitos"] + 1)
        ck = f"{r['semana']}_{treino_id}"
        st.subheader(f"📌 {p.get('dia_nome', 'Treino')}")
        if tipo_dia == "servico":
            st.caption("Hoje é dia de serviço. Se mesmo assim treinou, pode registrar abaixo.")
        st.caption("Em cada exercício: marque a execução, como foi e anote o resultado. Força: repetições de cada "
                   "série separadas por espaço (ex.: 8 7 6 5). Não fez? Marque ❌ Não fiz.")
        rasc = rascunho(dados, ck)
        for i_r, r_r in rasc["resultados"].items():  # resultados de cronômetro já guardados voltam para o formulário
            if i_r.isdigit() and int(i_r) < len(p.get("exercicios", [])):
                preencher_formulario(ck, int(i_r), tipo_registro(p["exercicios"][int(i_r)]), r_r, forcar=False)
        p_abd = next((x for x in list(provas) + B.PROVAS_CBMPE_2026 if x["id"] == "flexao_abdominal"), None)
        meta_abd = B.meta_para(p_abd, sexo) if p_abd else None
        respostas, erros = [], []
        for i, ex in enumerate(p.get("exercicios", [])):
            with st.container(border=True):
                st.markdown(f"**{i + 1}. {ex.get('nome', '')}** — alvo: `{ex.get('series', 1)}x {ex.get('reps', '')}`")
                if ex.get("detalhes"):
                    st.caption(f"ℹ️ {ex['detalhes']}")
                ja = " ✅" if str(i) in rasc["resultados"] else ""
                if B.eh_abdominal(ex):
                    with st.expander(f"⏱️ Cronômetro do abdominal – 1 minuto (cada Registrar = 1 série){ja}"):
                        cronometro_do_exercicio(ck, i, ex, rasc, perfil, meta_abd, repo, token)
                elif tipo_registro(ex) in ("corrida", "cronometrado", "tempo", "isometria"):
                    dica = " (cada Finalizar = 1 série)" if tipo_registro(ex) == "isometria" else ""
                    with st.expander(f"⏱️ Cronômetro deste exercício{dica}{ja}", expanded=ex.get("tipo") == "corrida"):
                        cronometro_do_exercicio(ck, i, ex, rasc, perfil, meta_abd, repo, token)
                resp, err = campos_registro(ex, f"{ck}_{i}", r_crono=rasc["resultados"].get(str(i)))
                if err:
                    st.error(err)
                    erros.append(err)
                respostas.append(resp)
        with st.expander("⏱️ Cronômetro livre (descanso entre séries, etc.)"):
            cronometro_livre(perfil)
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
                with st.spinner("Salvando no arquivo do treino (no último treino da semana, a IA monta a próxima)..."):
                    ok, msg, fechou = concluir_treino(repo, token, perfil, r["semana"], treino_id,
                                                      data_exec.isoformat(), rpe, respostas, obs,
                                                      ia=ia, editais=editais_globais(token))
                if ok:
                    st.session_state["tf_msg"] = (msg if fechou and msg
                                                  else f"Treino de {data_exec:%d/%m/%Y} salvo! Próximo treino liberado.")
                    st.rerun()
                else:
                    st.error(f"NÃO foi salvo: {msg}.")
