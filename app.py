import streamlit as st
import pandas as pd
import datetime
import sqlite3
import time
import math
import os
from zoneinfo import ZoneInfo
import taf_modulo  # NOVO (25/12/2026): treino do TAF
import edital_cfo  # NOVO (21/11/2026): itens do edital e avanço por matéria
import importlib
# NOVO (24/11/2026): o servidor guarda o módulo antigo na memória quando o app é atualizado;
# recarregar garante que o edital_cfo.py novo seja usado junto com o app.py novo.
edital_cfo = importlib.reload(edital_cfo)
import taf_base
importlib.reload(taf_base)  # cálculos do TAF (recarrega antes do módulo do treino)
taf_modulo = importlib.reload(taf_modulo)  # NOVO (25/12/2026): idem para o módulo do treino

st.set_page_config(page_title="Sistema de Estudos & Carreira", layout="wide", page_icon=os.path.join(os.path.dirname(os.path.abspath(__file__)), "icone.png"))

# -----------------------------------------------------------------------------
# BANCO DE DADOS DINÂMICO (CAMINHO ABSOLUTO FIXO)
# -----------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def hoje_local():
    """Data de hoje no horário do Recife (o servidor do Streamlit usa outro fuso)."""
    return datetime.datetime.now(ZoneInfo("America/Recife")).date()

# -----------------------------------------------------------------------------
# GUARDA PERMANENTE NA NUVEM (Supabase) + LOGIN
# O Streamlit Cloud apaga os arquivos quando o app dorme ou reinicia. Por isso o
# banco é baixado da nuvem ao entrar e enviado de volta a cada gravação.
# NOVO (24/10/2026): cada pessoa entra com usuário e senha e tem o SEU banco,
# separado na nuvem. A primeira conta criada é a do dono e herda os dados antigos.
# -----------------------------------------------------------------------------
import base64 as _b64, zlib as _zlib
import requests as _req

def _nuvem_basico():
    try:
        sec = st.secrets["nuvem"]
        url, chave = sec.get("url"), sec.get("chave_publica")
        if url and chave:
            return str(url).rstrip("/"), str(chave)
    except Exception:
        pass
    return None

def _rpc(nome, payload):
    url, chave = _nuvem_basico()
    r = _req.post(f"{url}/rest/v1/rpc/{nome}", json=payload, timeout=25,
                  headers={"apikey": chave, "Authorization": f"Bearer {chave}", "Content-Type": "application/json"})
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code}: {r.text[:200]}")
    return r.json() if r.text else None

def _usuario():
    return st.session_state.get("usuario")

def tela_login():
    st.title("🛡️ Sistema de Estudos")
    st.caption("Cada pessoa tem sua própria conta: ninguém vê os dados de ninguém.")
    if st.session_state.get("_avisos_login"):
        st.warning(st.session_state.pop("_avisos_login"))
    aba_entrar, aba_criar, aba_esqueci = st.tabs(["🔑 Entrar", "🆕 Criar conta", "❓ Esqueci a senha"])
    with aba_entrar:
        with st.form("form_entrar"):
            u = st.text_input("Usuário")
            s = st.text_input("Senha", type="password")
            if st.form_submit_button("Entrar", type="primary"):
                try:
                    r = _rpc("entrar", {"p_usuario": u, "p_senha": s})
                except Exception as e:
                    st.error(f"Não consegui falar com a nuvem. Tente de novo em 1 minuto. Detalhe: {str(e)[:150]}")
                else:
                    if r and r.get("ok"):
                        st.session_state["usuario"] = {"id": int(r["usuario_id"]), "nome": r["usuario"],
                                                       "admin": bool(r["admin"]), "sessao": r["sessao"]}
                        st.rerun()
                    else:
                        st.error((r or {}).get("mensagem", "Não foi possível entrar."))
    with aba_criar:
        st.write("Primeiro acesso? Escolha um usuário e uma senha.")
        with st.form("form_criar"):
            u = st.text_input("Usuário (letras minúsculas e números, sem espaços)")
            s1 = st.text_input("Senha (mínimo 6 caracteres)", type="password")
            s2 = st.text_input("Repita a senha", type="password")
            if st.form_submit_button("Criar conta", type="primary"):
                if s1 != s2:
                    st.error("As duas senhas não são iguais.")
                else:
                    try:
                        r = _rpc("criar_conta", {"p_usuario": u, "p_senha": s1})
                        if r and r.get("ok"):
                            e = _rpc("entrar", {"p_usuario": u, "p_senha": s1})
                            st.session_state["usuario"] = {"id": int(e["usuario_id"]), "nome": e["usuario"],
                                                           "admin": bool(e["admin"]), "sessao": e["sessao"]}
                            st.session_state["_avisos"] = [("success",
                                "Conta criada! Você é o dono do app: seus dados antigos foram ligados a esta conta."
                                if r.get("admin") else "Conta criada! Seu espaço começa vazio e é só seu.")]
                            st.rerun()
                        else:
                            st.error((r or {}).get("mensagem", "Não foi possível criar a conta."))
                    except Exception as e:
                        st.error(f"Não consegui falar com a nuvem. Tente de novo em 1 minuto. Detalhe: {str(e)[:150]}")
    with aba_esqueci:
        st.info("Peça ao dono do app para redefinir sua senha. Ele cria uma senha provisória para você; "
                "depois de entrar, troque-a no menu lateral em **🔐 Trocar minha senha**.")

LOGIN_ATIVO = _nuvem_basico() is not None
if LOGIN_ATIVO and not _usuario():
    tela_login()
    st.stop()

# cada usuário tem o seu arquivo de banco no servidor
DB_PATH = os.path.join(BASE_DIR, f"estudos_u{_usuario()['id']}.db" if _usuario() else "estudos_master.db")

def _nuvem_cfg():
    """(url, chave pública, sessão do usuário) ou None se a nuvem não estiver configurada."""
    b = _nuvem_basico()
    if b and _usuario():
        return b[0], b[1], _usuario()["sessao"]
    return None

def _marcar_sinc(caminho_db):
    """Anota o 'momento' do arquivo no último envio/download (arquivo .sinc ao lado do banco)."""
    try:
        with open(caminho_db + ".sinc", "w") as f:
            f.write(str(os.path.getmtime(caminho_db)))
    except Exception:
        pass

def _tem_mudanca_local(caminho_db, ts_nuvem):
    """True se o arquivo do servidor mudou depois da última sincronização."""
    if not os.path.exists(caminho_db):
        return False
    try:
        with open(caminho_db + ".sinc") as f:
            return os.path.getmtime(caminho_db) > float(f.read().strip()) + 1
    except Exception:
        # sem marcador (arquivos de antes desta versão): compara com a data da última cópia na nuvem
        return bool(ts_nuvem) and os.path.getmtime(caminho_db) > ts_nuvem + 5

@st.cache_resource
def _nuvem_estado_da_sessao(sessao, caminho_db):
    """Roda UMA vez por login: traz da nuvem a versão mais recente do banco DESTE usuário."""
    est = {"ativa": True, "status": "desligada", "ultima": None, "erro": ""}
    try:
        r = _rpc("ler_banco_u", {"p_sessao": sessao})
        if r and r.get("dados"):
            try:
                ts_nuvem = pd.to_datetime(r.get("criado_em")).timestamp()
            except Exception:
                ts_nuvem = None
            if _tem_mudanca_local(caminho_db, ts_nuvem):
                # o arquivo do servidor tem alterações que não chegaram à nuvem: guarda-as em vez de apagar
                est.update(status="ok", ultima=r.get("criado_em"), pendente=True)
            else:
                conteudo = _zlib.decompress(_b64.b64decode(r["dados"]))
                with open(caminho_db, "wb") as f:
                    f.write(conteudo)
                _marcar_sinc(caminho_db)
                est.update(status="ok", ultima=r.get("criado_em"), mtime_enviado=os.path.getmtime(caminho_db))
        else:
            if os.path.exists(caminho_db):
                os.remove(caminho_db)  # conta nova: começa vazia (nunca herda arquivo de outra sessão)
            est.update(status="vazia")
    except Exception as e:
        # Sem conseguir ler a nuvem, NÃO enviamos nada (para não sobrescrever seus dados com um banco vazio)
        est.update(status="erro", erro=str(e))
    return est

def nuvem_estado():
    cfg = _nuvem_cfg()
    if not cfg:
        return {"ativa": False, "status": "desligada", "ultima": None, "erro": ""}
    return _nuvem_estado_da_sessao(cfg[2], DB_PATH)

def nuvem_enviar():
    """Envia o banco inteiro do usuário para a nuvem. Devolve (ok, mensagem)."""
    est = nuvem_estado()
    if not est["ativa"]:
        return False, "nuvem desligada"
    if est["status"] == "erro":
        return False, "envio bloqueado: o app não conseguiu ler a nuvem ao abrir"
    try:
        mtime = os.path.getmtime(DB_PATH)
        with open(DB_PATH, "rb") as f:
            dados = _b64.b64encode(_zlib.compress(f.read(), 9)).decode()
        r = _rpc("salvar_banco_u", {"p_sessao": _nuvem_cfg()[2], "p_dados": dados})
        est.update(status="ok", ultima=(r or {}).get("criado_em"), mtime_enviado=mtime, pendente=False)
        _marcar_sinc(DB_PATH) if os.path.getmtime(DB_PATH) == mtime else None
        return True, "ok"
    except Exception as e:
        if "sessao invalida" in str(e):
            return False, "sua sessão expirou (7 dias). Toque em 🚪 Sair e entre de novo"
        return False, str(e)

def sincronizar_se_mudou():
    """Se o banco mudou desde o último envio (em QUALQUER tela), manda a cópia para a nuvem."""
    est = nuvem_estado()
    if not est["ativa"] or est["status"] not in ("ok", "vazia") or not os.path.exists(DB_PATH):
        return
    if est.get("pendente") or os.path.getmtime(DB_PATH) > est.get("mtime_enviado", 0):
        ok, det = nuvem_enviar()
        if not ok:
            st.error(f"☁️ Uma alteração NÃO foi guardada na nuvem ({det}). Ela continua no app; "
                     "o app tenta de novo na próxima ação.")

if LOGIN_ATIVO and "sessao invalida" in nuvem_estado().get("erro", ""):
    _nuvem_estado_da_sessao.clear()
    st.session_state.pop("usuario", None)
    st.session_state["_avisos_login"] = "Sua sessão expirou. Entre de novo."
    st.rerun()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

ORIENTACOES_PADRAO_PATH = os.path.join(BASE_DIR, "orientacoes_cfo.json")

def _linha_do_app(linha):
    """Linhas que o app mantém sozinho na orientação do bloco (links de revisão interativa e de apostila)."""
    l = linha.strip()
    # NOVO (16/12/2026): a linha do quiz interativo da apostila (📝 **Questões (quiz interativo)) também é mantida pelo app.
    return (l.startswith("🔁 **Revisões interativas") or l.startswith("📄 **Apostila") or l.startswith("📝 **Questões (quiz interativo)")
            or l.startswith("📈 **Ficha de evolução"))   # NOVO (20/12/2026): ficha de evolução da redação

def _chave_topico(nome):
    """Mesma limpeza de limpar_nome_topico (que é definida mais abaixo e ainda não existe quando o banco é preparado)."""
    import re
    t = str(nome).split(" · ", 1)[-1].strip()
    t = re.sub(r"\s*\((parte \d+|questões)\)\s*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(Lei seca|Continuação):\s*", "", t, flags=re.IGNORECASE)
    return t.strip()

def carregar_orientacoes_padrao(c):
    """Carrega as orientações que vêm com o app (orientacoes_cfo.json).
    Só grava quando o arquivo muda, e nunca substitui uma orientação que você editou."""
    if not os.path.exists(ORIENTACOES_PADRAO_PATH):
        return
    try:
        with open(ORIENTACOES_PADRAO_PATH, "rb") as f:
            conteudo = f.read()
        import hashlib, json
        assinatura = hashlib.sha1(conteudo + b"|linhas-do-app-v2").hexdigest()
        c.execute("SELECT valor FROM configuracoes WHERE chave = 'orientacoes_padrao_versao'")
        res = c.fetchone()
        if res and res[0] == assinatura:
            return
        dados = json.loads(conteudo.decode("utf-8"))
        for o in dados.get("orientacoes", []):
            materia, topico, texto = (str(o.get(k, "")).strip() for k in ("materia", "topico", "texto"))
            if materia and topico and texto:
                c.execute("""INSERT INTO orientacoes (materia, topico, texto, origem) VALUES (?, ?, ?, 'padrao')
                             ON CONFLICT(materia, topico) DO UPDATE SET texto = excluded.texto
                             WHERE orientacoes.origem = 'padrao'""", (materia, topico, texto))
        # NOVO (13/12/2026): nas orientações que você editou, as linhas que o app mantém
        # (🔁 revisões interativas e 📄 apostila) também são atualizadas; o resto do seu texto fica como está.
        padrao = {}
        for o in dados.get("orientacoes", []):
            materia, topico, texto = (str(o.get(k, "")).strip() for k in ("materia", "topico", "texto"))
            if materia and topico:
                padrao[(materia, _chave_topico(topico))] = [l for l in texto.split("\n") if _linha_do_app(l)]
        for materia, topico, texto in c.execute("SELECT materia, topico, texto FROM orientacoes WHERE origem = 'usuario'").fetchall():
            gerenciadas = padrao.get((materia, _chave_topico(topico)))
            if gerenciadas is None:
                continue
            proprias = [l for l in (texto or "").split("\n") if not _linha_do_app(l)]
            novo = "\n".join(gerenciadas + proprias).strip()
            if novo != (texto or "").strip():
                c.execute("UPDATE orientacoes SET texto = ? WHERE materia = ? AND topico = ?", (novo, materia, topico))
        c.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('orientacoes_padrao_versao', ?)",
                  (assinatura,))
    except Exception:
        pass  # se o arquivo estiver com problema, o app continua funcionando sem ele

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS metas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT UNIQUE,
                    tipo TEXT,
                    ativa INTEGER DEFAULT 1
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS materias (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    meta_id INTEGER,
                    nome TEXT,
                    FOREIGN KEY(meta_id) REFERENCES metas(id) ON DELETE CASCADE
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS topicos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    materia_id INTEGER,
                    nome TEXT,
                    teoria INTEGER DEFAULT 0,
                    resumo INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'Pendente',
                    FOREIGN KEY(materia_id) REFERENCES materias(id) ON DELETE CASCADE
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS exercicios (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    data TEXT,
                    topico_id INTEGER,
                    acertos INTEGER,
                    erros INTEGER,
                    FOREIGN KEY(topico_id) REFERENCES topicos(id) ON DELETE CASCADE
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS configuracoes (
                    chave TEXT PRIMARY KEY,
                    valor TEXT
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS orientacoes (
                    materia TEXT,
                    topico TEXT,
                    texto TEXT,
                    PRIMARY KEY (materia, topico)
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS editais (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT UNIQUE,
                    conteudo TEXT,
                    ajustes TEXT
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS sessoes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    data TEXT,
                    topico_id INTEGER,
                    minutos INTEGER,
                    origem TEXT DEFAULT 'app',
                    FOREIGN KEY(topico_id) REFERENCES topicos(id) ON DELETE CASCADE
                )''')
    # NOVO: notas das redações (critérios do edital CBMPE 002/2026, cargo de Oficial)
    c.execute('''CREATE TABLE IF NOT EXISTS redacoes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    data TEXT,
                    tema TEXT,
                    linhas INTEGER,
                    a1 REAL, a2 REAL, a3 REAL, a4 REAL,
                    total REAL,
                    zerada INTEGER DEFAULT 0,
                    motivo_zero TEXT,
                    comentario TEXT
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS cronometro_estado (
                    topico_id INTEGER PRIMARY KEY,
                    status TEXT,
                    fim_timestamp REAL,
                    segundos_pausados INTEGER
                )''')

    # NOVO: colunas do cronograma semanal (adicionadas só se ainda não existirem;
    # os dados que você já tem no banco não são apagados)
    colunas_existentes = [col[1] for col in c.execute("PRAGMA table_info(topicos)").fetchall()]
    novas_colunas = {
        "semana": "INTEGER",              # 1 a 20
        "dia": "INTEGER",                 # 0 = Segunda ... 4 = Sexta
        "ordem": "INTEGER",               # ordem do bloco dentro do dia
        "bloco": "TEXT",                  # Bloco 1, Bloco 2, Bloco 3
        "minutos_planejados": "INTEGER",  # duração prevista
        "minutos_estudados": "INTEGER DEFAULT 0",
        "anotacao": "TEXT",               # NOVO (01/11/2026): onde parei / observação do bloco
        "estudado": "TEXT",               # NOVO (17/11/2026): o que estudei de fato (registro com data)
        "analise_ia": "TEXT",             # NOVO (17/11/2026): última análise da IA (Gemini) sobre o bloco
        "adiado_vezes": "INTEGER DEFAULT 0"  # NOVO (17/11/2026): quantas vezes o bloco foi adiado ("Hoje não")
    }
    for nome_col, tipo_col in novas_colunas.items():
        if nome_col not in colunas_existentes:
            c.execute(f"ALTER TABLE topicos ADD COLUMN {nome_col} {tipo_col}")

    # NOVO: marca de quem escreveu a orientação ('padrao' = veio com o app; 'usuario' = você editou)
    colunas_orient = [col[1] for col in c.execute("PRAGMA table_info(orientacoes)").fetchall()]
    if "origem" not in colunas_orient:
        c.execute("ALTER TABLE orientacoes ADD COLUMN origem TEXT DEFAULT 'usuario'")
    # NOVO (11/11/2026): baterias com vários tópicos (lote = mesma bateria; assuntos = lista quando só se sabe o total)
    # NOVO (20/11/2026): sessões de tempo ligadas a um registro de questões (para apagar junto)
    if "ref" not in [col[1] for col in c.execute("PRAGMA table_info(sessoes)").fetchall()]:
        c.execute("ALTER TABLE sessoes ADD COLUMN ref TEXT")
    colunas_ex = [col[1] for col in c.execute("PRAGMA table_info(exercicios)").fetchall()]
    for nome_col in ("lote", "bateria", "assuntos", "detalhes"):   # detalhes (01/12/2026): JSON do quiz do caderno
        if nome_col not in colunas_ex:
            c.execute(f"ALTER TABLE exercicios ADD COLUMN {nome_col} TEXT")
    # Ajuste de títulos ao edital (só troca o nome; o progresso do bloco é mantido)
    for antigo, novo in (("Estatuto (Lei 6.783): disposições gerais, hierarquia e disciplina",
                          "Estatuto (Lei 6.783): hierarquia e disciplina"),
                         ("70 questões em 3 h + redação em 1 h", "70 questões + redação em 5 h")):
        c.execute("UPDATE topicos SET nome = REPLACE(nome, ?, ?) WHERE nome LIKE ?", (antigo, novo, f"%{antigo}%"))
        c.execute("UPDATE OR IGNORE orientacoes SET topico = REPLACE(topico, ?, ?) WHERE topico LIKE ? AND origem = 'usuario'",
                  (antigo, novo, f"%{antigo}%"))
        c.execute("DELETE FROM orientacoes WHERE topico LIKE ? AND origem = 'padrao'", (f"%{antigo}%",))
    c.execute("INSERT OR IGNORE INTO configuracoes (chave, valor) VALUES ('banco_criado_em', ?)",
              (datetime.datetime.now(ZoneInfo('America/Recife')).strftime('%d/%m/%Y %H:%M'),))
    carregar_orientacoes_padrao(c)

    # Auto-correção para "portugês" -> "Português" no banco
    c.execute("UPDATE materias SET nome = REPLACE(nome, 'portugês', 'português') WHERE nome LIKE '%portugês%'")
    c.execute("UPDATE materias SET nome = REPLACE(nome, 'Portugês', 'Português') WHERE nome LIKE '%Portugês%'")
    c.execute("UPDATE materias SET nome = REPLACE(nome, 'PORTUGÊS', 'PORTUGUÊS') WHERE nome LIKE '%PORTUGÊS%'")
    
    # NOVO: desliga cronômetros esquecidos em blocos já concluídos
    c.execute("DELETE FROM cronometro_estado WHERE topico_id IN (SELECT id FROM topicos WHERE status = 'Concluído')")

    # NOVO (16/11/2026): simulados guardados à parte das questões do dia a dia
    # NOVO (17/11/2026): revisões semanais feitas pela IA (Gemini)
    c.execute('''CREATE TABLE IF NOT EXISTS revisoes_ia (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, meta_id INTEGER, data TEXT, periodo TEXT, texto TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS simulados (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, meta_id INTEGER, nome TEXT, data TEXT,
                    total_questoes INTEGER, minutos INTEGER, criado_em TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS simulado_itens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, simulado_id INTEGER, materia TEXT, assunto TEXT,
                    topico_id INTEGER, acertos INTEGER, respondidas INTEGER,
                    certeza_acertos INTEGER, certeza_resp INTEGER, chute_acertos INTEGER, chute_resp INTEGER)''')
    # NOVO (28/11/2026): assuntos revisados nos blocos de revisão direcionada (para o rodízio)
    c.execute('''CREATE TABLE IF NOT EXISTS revisao_assuntos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, meta_id INTEGER, materia TEXT, assunto TEXT,
                    data TEXT, topico_id INTEGER, tipo TEXT)''')
    # transfere para as tabelas novas os simulados que tenham sido importados como questões (versão de 16/11)
    c.execute("SELECT valor FROM configuracoes WHERE chave = 'simulados_migrados_v1'")
    if not c.fetchone():
        try:
            lotes = c.execute("""SELECT e.lote, MIN(e.bateria), MIN(e.data), MIN(m.meta_id) FROM exercicios e
                                 JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                                 WHERE e.lote IS NOT NULL AND e.bateria LIKE 'Simulado%' GROUP BY e.lote""").fetchall()
            for lote, nome, data, meta in lotes:
                c.execute("INSERT INTO simulados (meta_id, nome, data, total_questoes, minutos, criado_em) VALUES (?,?,?,?,?,?)",
                          (meta, nome, data, None, None, data))
                sid = c.lastrowid
                for mat, ass, tid, a, e in c.execute("""SELECT m.nome, e.assuntos, e.topico_id, e.acertos, e.erros
                                                         FROM exercicios e JOIN topicos t ON e.topico_id = t.id
                                                         JOIN materias m ON t.materia_id = m.id WHERE e.lote = ?""", (lote,)).fetchall():
                    c.execute("INSERT INTO simulado_itens (simulado_id, materia, assunto, topico_id, acertos, respondidas) VALUES (?,?,?,?,?,?)",
                              (sid, mat, ass, tid, a, a + e))
                c.execute("DELETE FROM exercicios WHERE lote = ?", (lote,))
            c.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('simulados_migrados_v1', '1')")
        except Exception:
            pass
    conn.commit()
    conn.close()

nuvem_estado()
init_db()

def normalizar_nome_materia(nome):
    if not nome:
        return nome
    nome_corrigido = str(nome).strip()
    nome_corrigido = nome_corrigido.replace('portugês', 'português')
    nome_corrigido = nome_corrigido.replace('Portugês', 'Português')
    nome_corrigido = nome_corrigido.replace('PORTUGÊS', 'PORTUGUÊS')
    return nome_corrigido

# -----------------------------------------------------------------------------
# CRONÔMETRO
# -----------------------------------------------------------------------------
def get_timer_state(topico_id, duracao_padrao_segundos):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT status, fim_timestamp, segundos_pausados FROM cronometro_estado WHERE topico_id = ?", (int(topico_id),))
    res = c.fetchone()
    conn.close()
    
    agora = time.time()
    
    if not res:
        return {'status': 'STOPPED', 'restante': duracao_padrao_segundos}
        
    status, fim_ts, seg_pausados = res
    
    if status == 'RODANDO':
        # NOVO: ao chegar no zero o cronômetro NÃO para: o "restante" fica negativo,
        # e a tela mostra isso como tempo extra (contagem positiva a partir do zero)
        return {'status': 'RODANDO', 'restante': int(math.floor(fim_ts - agora))}
    
    elif status == 'PAUSADO':
        return {'status': 'PAUSADO', 'restante': seg_pausados}
        
    return {'status': 'STOPPED', 'restante': duracao_padrao_segundos}

def set_timer_start(topico_id, segundos_restantes):
    fim_ts = time.time() + segundos_restantes
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        INSERT OR REPLACE INTO cronometro_estado (topico_id, status, fim_timestamp, segundos_pausados)
        VALUES (?, 'RODANDO', ?, ?)
    """, (int(topico_id), fim_ts, segundos_restantes))
    conn.commit()
    conn.close()

def set_timer_pause(topico_id, segundos_restantes):
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        INSERT OR REPLACE INTO cronometro_estado (topico_id, status, fim_timestamp, segundos_pausados)
        VALUES (?, 'PAUSADO', 0, ?)
    """, (int(topico_id), int(segundos_restantes)))
    conn.commit()
    conn.close()

def set_timer_stop(topico_id):
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM cronometro_estado WHERE topico_id = ?", (int(topico_id),))
    conn.commit()
    conn.close()

# -----------------------------------------------------------------------------
# CÁLCULO DE NÍVEL DE DOMÍNIO
# -----------------------------------------------------------------------------
def calcular_nivel_materia(materia_id, conn):
    query_topicos = "SELECT status, teoria FROM topicos WHERE materia_id = ?"
    df_topicos = pd.read_sql_query(query_topicos, conn, params=(int(materia_id),))
    
    if df_topicos.empty:
        return 5.0
        
    total_topicos = len(df_topicos)
    concluidos = len(df_topicos[(df_topicos['status'] == 'Concluído') | (df_topicos['teoria'] == 1)])
    parciais = len(df_topicos[(df_topicos['status'] == 'Parcial') & (df_topicos['teoria'] == 0)])
    
    pct_teoria = ((concluidos + (0.5 * parciais)) / total_topicos) * 10.0
    
    query_ex = """
        SELECT e.acertos, e.erros 
        FROM exercicios e
        JOIN topicos t ON e.topico_id = t.id
        WHERE t.materia_id = ?
    """
    df_ex = pd.read_sql_query(query_ex, conn, params=(int(materia_id),))
    
    if df_ex.empty:
        return round(pct_teoria, 1)
        
    total_acertos = df_ex['acertos'].sum()
    total_erros = df_ex['erros'].sum()
    total_q = total_acertos + total_erros
    
    if total_q == 0:
        return round(pct_teoria, 1)
        
    taxa_acerto = total_acertos / total_q
    score_pratica = taxa_acerto * 10.0
    
    peso_questoes = min(1.0, total_q / 30.0) * 0.6
    peso_teoria = 1.0 - peso_questoes
    
    nivel_calculado = (pct_teoria * peso_teoria) + (score_pratica * peso_questoes)
    return round(nivel_calculado, 1)

def get_config(chave, valor_padrao):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT valor FROM configuracoes WHERE chave = ?", (chave,))
    res = c.fetchone()
    conn.close()
    return res[0] if res else valor_padrao

def set_config(chave, valor):
    conn = get_db()
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES (?, ?)", (chave, str(valor)))
    conn.commit()
    conn.close()

# -----------------------------------------------------------------------------
# NOVO: CRONOGRAMA CFO CBMPE 2027 (20 semanas, de 12/10/2026 a 26/02/2027)
# -----------------------------------------------------------------------------
CRONO_META_NOME = "CFO CBMPE 2027"
CRONO_INICIO = datetime.date(2026, 10, 12)  # segunda-feira da semana 1
DIAS_SEMANA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]

LEG, CF, ADM, DPM = "Legislação dos Militares de PE", "Direito Constitucional", "Direito Administrativo", "Direito Penal Militar"
PORT, RED, REV, SIM = "Língua Portuguesa", "Redação", "Revisão", "Simulados"
MAPA_ROTATIVO = {"Est": "Estatística", "Mat": "Matemática", "Fís": "Física", "Quím": "Química",
                 "Bio": "Biologia", "Info": "Informática", "Inglês/Espanhol": "Língua Estrangeira"}

_LEG = ["Estatuto (Lei 6.783): hierarquia e disciplina", "Estatuto: cargo e função, obrigações e deveres",
        "Estatuto: direitos, prerrogativas, férias e licenças", "Estatuto: situações especiais e proteção social",
        "Estatuto: desligamento, exclusão, tempo de serviço", "Cód. Disciplinar (Lei 11.817): regime disciplinar e transgressões",
        "Cód. Disciplinar: penas e medidas administrativas", "Cód. Disciplinar: processo, recursos, comissões recursais",
        "Cód. Disciplinar: cancelamento, recompensas, transgressões em espécie", "Decreto 50.014/2020",
        "Lei 15.187/2013 (CBMPE): generalidades e organização", "Lei 15.187/2013: atribuições e pessoal",
        "Lei 14.751/2023: princípios, competências, quadros", "Lei 14.751/2023: direitos, garantias, ingresso",
        "2ª passada: Estatuto + Cód. Disciplinar em questões", "2ª passada: Decreto, Lei 15.187 e Lei 14.751 em questões"]
# Constitucional: (terça, sexta) nas semanas ímpares; só terça nas pares
_CF = [("Constituição: conceito e classificação", "Poder constituinte"), ("Eficácia e aplicabilidade das normas constitucionais",),
       ("Direitos individuais (art. 5º) – parte 1", "Art. 5º – parte 2 e remédios constitucionais"), ("Direitos sociais e nacionalidade",),
       ("Direitos políticos e partidos", "Organização do Estado: federação e União"), ("Estados, Municípios e repartição de competências",),
       ("Administração Pública (arts. 37 a 41)", "Militares dos Estados (art. 42)"), ("Poder Legislativo",),
       ("Poder Executivo", "Poder Judiciário"), ("Funções essenciais à Justiça",),
       ("Estado de defesa e estado de sítio", "Segurança pública (art. 144) e Forças Armadas"), ("Ordem social",),
       ("Controle de constitucionalidade: difuso e concentrado", "ADI, ADC, ADO e ADPF"), ("Constituição do Estado de Pernambuco",),
       ("ECA (Lei 8.069/1990)", "Lei Maria da Penha e Estatuto da Juventude"), ("Súmulas, jurisprudência e questões AOCP",)]
_ADM = ["Estado, governo e administração; fontes", "Princípios da administração", "Centralização, descentralização e desconcentração",
        "Administração indireta", "Agentes públicos: espécies, cargo, emprego, função", "Agentes: provimento, vacância e acumulação",
        "Agentes: regime disciplinar e responsabilidades", "Poderes: vinculado, discricionário, hierárquico, disciplinar, regulamentar",
        "Poder de polícia e abuso de poder", "Ato administrativo: requisitos e atributos", "Ato: classificação e espécies",
        "Ato: anulação, revogação e convalidação", "Serviços públicos", "Controle da administração",
        "Responsabilidade civil do Estado", "Questões AOCP"]
# Penal Militar: (quinta, sexta) nas semanas pares; só quinta nas ímpares
_DPM = [("Aplicação da lei penal militar",), ("Crime militar: art. 9º do CPM e Lei 13.491/2017", "Crime militar próprio e impróprio + questões"),
        ("Tempo e lugar do crime; dolo e culpa",), ("Excludentes de ilicitude e culpabilidade", "Imputabilidade penal"),
        ("Concurso de agentes",), ("Penas principais", "Penas acessórias"), ("Aplicação da pena e suspensão condicional",),
        ("Medidas de segurança", "Questões AOCP"), ("Ação penal militar",), ("Extinção da punibilidade", "Prescrição"),
        ("Crimes contra a autoridade e a disciplina",), ("Crimes contra o serviço e o dever militar", "Demais crimes contra o serviço militar"),
        ("Crimes contra a administração militar",), ("Crimes contra a pessoa e o patrimônio", "Crimes em tempo de guerra (visão geral)"),
        ("Súmulas do STF, STJ e STM",), ("Questões AOCP", "Questões AOCP e revisão")]
_ROT = [("Est: conceitos e apresentação de dados", "Mat: conjuntos numéricos, razão, proporção e porcentagem", "Quím: fogo, combustão, petróleo e combustíveis"),
        ("Est: média, moda, mediana", "Fís: grandezas, vetores e cinemática (MU e MUV)", "Bio: citologia e metabolismo"),
        ("Est: variância, desvio, CV, boxplot", "Info: segurança da informação", "Quím: misturas, átomo e tabela periódica"),
        ("Mat: juros, PA e PG", "Fís: dinâmica (Leis de Newton), quantidade de movimento e equilíbrio", "Bio: ecologia"),
        ("Est: probabilidade", "Inglês/Espanhol: Espanhol: interpretação de textos e determinantes", "Quím: ligações e funções inorgânicas"),
        ("Mat: geometria plana e espacial", "Fís: hidrostática e empuxo", "Bio: saúde, doenças e primeiros socorros"),
        ("Est: variáveis aleatórias e distribuições", "Info: Windows 11, hardware e backup", "Quím: gases, soluções, estequiometria e água"),
        ("Mat: funções (inclusive exponencial e logarítmica), equações e inequações", "Fís: trabalho, energia, potência e gravitação", "Bio: genética e biotecnologia"),
        ("Est: testes t, F e ANOVA (interpretação)", "Inglês/Espanhol: Espanhol: substantivos, adjetivos e pronomes", "Quím: produtos perigosos, oxirredução e siderurgia"),
        ("Mat: contagem e probabilidade", "Fís: termologia e gases", "Bio: evolução, classificação, embriologia e fisiologia humana"),
        ("Est: regressão linear", "Info: Excel e Calc", "Quím: termoquímica, cinética, equilíbrio e pH"),
        ("Fís: eletrostática, eletrodinâmica e magnetismo", "Inglês/Espanhol: Espanhol: verbos, advérbios, preposições e conjunções", "Bio: biomas e problemas ambientais"),
        ("Est: questões AOCP", "Info: internet, nuvem e editores (Word/Writer e PowerPoint/Impress)", "Quím: orgânica I: carbono, cadeias, funções e nomenclatura"),
        ("Mat: trigonometria, geometria analítica e sistemas", "Fís: óptica e ondas", "Bio: questões AOCP"),
        ("Est: revisão e questões", "Inglês/Espanhol: Espanhol: acentuação, heterossemânticos e questões", "Quím: orgânica II: isomeria, acidez, reações, polímeros e radioatividade"),
        ("Mat: questões mistas de Matemática e Física", "Info: questões", "Quím: questões mistas de Química e Biologia")]
_PORT = ["Interpretação, tipologia e gêneros textuais", "Classes de palavras I", "Classes de palavras II", "Funções do QUE e do SE",
         "Termos da oração", "Coordenação e subordinação", "Pontuação", "Concordância", "Regência e crase", "Colocação pronominal",
         "Ortografia e acentuação", "Coesão e relações semânticas", "Figuras de linguagem, significação e formação de palavras",
         "Variação linguística e interpretação", "Questões AOCP", "Questões AOCP"]

def gerar_cronograma_cfo():
    """Monta a lista de blocos de estudo das 20 semanas: (semana, dia, ordem, bloco, minutos, matéria, tópico)."""
    itens = []
    def add(sem, dia, ordem, bloco, minutos, materia, topico):
        itens.append((sem, dia, ordem, bloco, minutos, materia, topico))
    def rotativo(texto):
        prefixo, assunto = texto.split(": ", 1)
        return MAPA_ROTATIVO[prefixo], assunto

    # Semanas 1 a 16: fases 1 (base) e 2 (aprofundamento com questões)
    for i in range(16):
        s = i + 1
        add(s, 0, 1, "Bloco 1", 120, LEG, _LEG[i])
        add(s, 0, 2, "Bloco 2", 90, PORT, _PORT[i])
        add(s, 0, 3, "Bloco 3", 30, LEG, "Lei seca: " + _LEG[i])
        add(s, 1, 1, "Bloco 1", 120, CF, _CF[i][0])
        add(s, 1, 2, "Bloco 2", 90, *rotativo(_ROT[i][0]))
        add(s, 1, 3, "Bloco 3", 30, REV, "Caderno de erros")
        add(s, 2, 1, "Bloco 1", 120, ADM, _ADM[i])
        add(s, 2, 2, "Bloco 2", 90, *rotativo(_ROT[i][1]))
        add(s, 2, 3, "Bloco 3", 30, REV, "Caderno de erros")
        add(s, 3, 1, "Bloco 1", 60, DPM, _DPM[i][0])
        add(s, 3, 2, "Bloco 1", 60, LEG, "Continuação: " + _LEG[i])
        add(s, 3, 3, "Bloco 2", 90, *rotativo(_ROT[i][2]))
        add(s, 3, 4, "Bloco 3", 30, LEG, "Lei seca: " + _LEG[i])
        if s % 2 == 1:
            add(s, 4, 1, "Bloco 1", 120, CF, _CF[i][1])
        else:
            add(s, 4, 1, "Bloco 1", 120, DPM, _DPM[i][1])
        add(s, 4, 2, "Bloco 2", 90, RED, "Redação semanal (15 a 20 linhas, cronometrada)")
        add(s, 4, 3, "Bloco 3", 30, REV, "Revisão da semana")

    # Semanas 17, 19 e 20: fase 3 (revisão e simulados)
    b2 = {17: ((PORT, "Revisão e questões"), ("Estatística", "Revisão e questões"),
               ("Química", "Revisão de Química e Biologia"), ("Matemática", "Revisão de Matemática e Física")),
          19: ((PORT, "Revisão e questões"), ("Informática", "Revisão de Informática e Língua Estrangeira"),
               ("Estatística", "Revisão e questões"), ("Física", "Revisão de Física, Química e Biologia")),
          20: ((PORT, "Revisão leve"), ("Estatística", "Revisão leve"),
               ("Informática", "Revisão leve de Informática e Língua Estrangeira"), ("Matemática", "Exatas mistas: revisão leve"))}
    for s in (17, 19, 20):
        for dia, mat in enumerate((LEG, CF, ADM, DPM)):
            add(s, dia, 1, "Bloco 1", 120, mat, "Revisão geral + questões AOCP" if s < 20 else "Revisão leve")
            add(s, dia, 2, "Bloco 2", 90, *b2[s][dia])
            add(s, dia, 3, "Bloco 3", 30, REV, "Caderno de erros")
    add(17, 4, 1, "Simulado", 240, SIM, "Simulado 1: 70 questões + redação em 5 h")
    add(19, 4, 1, "Simulado", 240, SIM, "Simulado 2: 70 questões + redação em 5 h")
    add(20, 4, 1, "Bloco 1", 120, LEG, "Só lei seca, nada de conteúdo novo (prova no domingo, 28/02)")

    # Semana 18: Carnaval (semana reduzida, 8 h)
    add(18, 3, 1, "Bloco 1", 120, LEG, "Revisão (semana de Carnaval)")
    add(18, 3, 2, "Bloco 1", 120, DPM, "Revisão (semana de Carnaval)")
    add(18, 4, 1, "Bloco 1", 120, CF, "Revisão (semana de Carnaval)")
    add(18, 4, 2, "Bloco 2", 120, RED, "Redação (semana de Carnaval)")
    return itens

def nome_topico_crono(semana, dia, topico, inicio_crono=CRONO_INICIO):
    data_bloco = inicio_crono + datetime.timedelta(weeks=semana - 1, days=dia)
    return f"S{semana:02d} {DIAS_SEMANA[dia][:3]} {data_bloco:%d/%m} · {topico}"

def carregar_cronograma(conn, nome_objetivo, inicio_crono, itens, tipo="Concurso", substituir=False):
    """Cria o objetivo, as matérias e os tópicos de um cronograma.
    itens = lista de (semana, dia, ordem, bloco, minutos, matéria, tópico). Retorna quantos blocos foram criados."""
    c = conn.cursor()
    c.execute("SELECT id FROM metas WHERE nome = ?", (nome_objetivo,))
    existente = c.fetchone()
    if existente:
        if not substituir:
            return 0
        c.execute("DELETE FROM metas WHERE id = ?", (existente[0],))  # apaga matérias, tópicos e questões dele (CASCADE)
    c.execute("INSERT INTO metas (nome, tipo) VALUES (?, ?)", (nome_objetivo, tipo))
    meta_id = c.lastrowid
    ids_materias = {}
    total = 0
    for semana, dia, ordem, bloco, minutos, materia, topico in itens:
        materia = normalizar_nome_materia(materia)
        if materia not in ids_materias:
            c.execute("INSERT INTO materias (meta_id, nome) VALUES (?, ?)", (meta_id, materia))
            ids_materias[materia] = c.lastrowid
        c.execute("""INSERT INTO topicos (materia_id, nome, semana, dia, ordem, bloco, minutos_planejados, minutos_estudados)
                     VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                  (ids_materias[materia], nome_topico_crono(semana, dia, topico, inicio_crono),
                   semana, dia, ordem, bloco, minutos))
        total += 1
    conn.commit()
    set_config(f"cronograma_inicio_{meta_id}", inicio_crono.isoformat())
    return total

def carregar_cronograma_cfo(conn, substituir=False):
    return carregar_cronograma(conn, CRONO_META_NOME, CRONO_INICIO, gerar_cronograma_cfo(), "Concurso", substituir)

def ler_arquivo_cronograma(conteudo_bytes):
    """Lê e confere o arquivo .json de cronograma gerado pelo Claude.
    Retorna (dados, erros). 'dados' só vem preenchido se não houver erros."""
    import json
    erros = []
    try:
        dados = json.loads(conteudo_bytes.decode("utf-8-sig"))
    except Exception as e:
        return None, [f"O arquivo não é um JSON válido ({e})."]
    if not isinstance(dados, dict):
        return None, ["O arquivo não tem o formato esperado."]
    objetivo = str(dados.get("objetivo", "")).strip()
    if not objetivo:
        erros.append("Falta o campo 'objetivo' (nome do concurso).")
    try:
        inicio_crono = datetime.date.fromisoformat(str(dados.get("inicio", "")))
        if inicio_crono.weekday() != 0:
            erros.append("A data de 'inicio' precisa ser uma segunda-feira.")
    except ValueError:
        inicio_crono = None
        erros.append("O campo 'inicio' precisa ser uma data no formato AAAA-MM-DD.")
    blocos = dados.get("blocos")
    itens = []
    if not isinstance(blocos, list) or not blocos:
        erros.append("Falta a lista 'blocos' com os blocos de estudo.")
    else:
        for n, b in enumerate(blocos, start=1):
            try:
                semana, dia = int(b["semana"]), int(b["dia"])
                ordem, minutos = int(b.get("ordem", 1)), int(b["minutos"])
                materia, topico = str(b["materia"]).strip(), str(b["topico"]).strip()
                bloco = str(b.get("bloco", "Bloco")).strip()
            except (KeyError, TypeError, ValueError):
                erros.append(f"Bloco nº {n}: falta algum campo ou há valor inválido.")
                continue
            if semana < 1 or not (0 <= dia <= 6) or minutos <= 0 or not materia or not topico:
                erros.append(f"Bloco nº {n}: semana, dia (0 a 6), minutos, matéria ou tópico fora do padrão.")
                continue
            itens.append((semana, dia, ordem, bloco, minutos, materia, topico))
    if erros:
        return None, erros[:10]
    return {"objetivo": objetivo, "tipo": str(dados.get("tipo", "Concurso")), "inicio": inicio_crono,
            "data_prova": str(dados.get("data_prova", "")), "itens": itens}, []

def gerar_json_cronograma_cfo():
    """Exporta o cronograma CFO no mesmo formato do importador (serve de modelo)."""
    import json
    blocos = [{"semana": s, "dia": d, "ordem": o, "bloco": b, "minutos": m, "materia": mat, "topico": t}
              for s, d, o, b, m, mat, t in gerar_cronograma_cfo()]
    return json.dumps({"versao": 1, "objetivo": CRONO_META_NOME, "tipo": "Concurso",
                       "inicio": CRONO_INICIO.isoformat(), "data_prova": "2027-02-28", "blocos": blocos},
                      ensure_ascii=False, indent=1)

# -----------------------------------------------------------------------------
# NOVO: PLANEJADOR (o app distribui o tempo pelo peso, prioridade e conhecimento)
# -----------------------------------------------------------------------------
FATOR_PRIORIDADE = {"Alta": 1.5, "Média": 1.0, "Baixa": 0.65}
FATOR_CONHECIMENTO = {0: 1.6, 1: 1.45, 2: 1.3, 3: 1.15, 4: 1.0, 5: 0.85}
PESO_TOPICO = {"Alta": 3, "Média": 2, "Baixa": 1}
LEGENDA_CONHECIMENTO = {0: "não sei nada", 1: "muito pouco", 2: "pouco", 3: "razoável",
                        4: "bom", 5: "bom conhecimento e facilidade"}

def ler_arquivo_edital(dados):
    """Confere um edital (formato com 'materias'). Retorna (edital, erros)."""
    erros = []
    objetivo = str(dados.get("objetivo", "")).strip()
    if not objetivo:
        erros.append("Falta o campo 'objetivo' (nome do concurso).")
    try:
        data_prova = datetime.date.fromisoformat(str(dados.get("data_prova", "")))
    except ValueError:
        data_prova = None
        erros.append("O campo 'data_prova' precisa ser uma data no formato AAAA-MM-DD.")
    materias = []
    lista = dados.get("materias")
    if not isinstance(lista, list) or not lista:
        erros.append("Falta a lista 'materias'.")
        lista = []
    for n, m in enumerate(lista, start=1):
        try:
            nome = str(m["nome"]).strip()
            pontos = float(m.get("pontos", m.get("questoes", 0)))
        except (KeyError, TypeError, ValueError):
            erros.append(f"Matéria nº {n}: falta o nome ou os pontos.")
            continue
        prioridade = str(m.get("prioridade", "Média")).strip().capitalize().replace("Media", "Média")
        if prioridade not in FATOR_PRIORIDADE:
            prioridade = "Média"
        topicos = []
        for t in m.get("topicos", []):
            if isinstance(t, dict):
                tn, tp = str(t.get("nome", "")).strip(), str(t.get("prioridade", "Média")).strip().capitalize().replace("Media", "Média")
            else:
                tn, tp = str(t).strip(), "Média"
            if tn:
                topicos.append({"nome": tn, "prioridade": tp if tp in PESO_TOPICO else "Média"})
        if not nome or pontos <= 0:
            erros.append(f"Matéria nº {n}: nome vazio ou pontos igual a zero.")
            continue
        tipo = str(m.get("tipo", "")).strip().lower()
        if not topicos and tipo != "redacao":
            erros.append(f"Matéria '{nome}': lista de tópicos vazia.")
            continue
        materias.append({"nome": nome, "bloco": str(m.get("bloco", "")), "questoes": m.get("questoes"),
                         "pontos": pontos, "prioridade": prioridade, "tipo": tipo,
                         "conhecimento": max(0, min(5, int(m.get("conhecimento", 3)))) if str(m.get("conhecimento", 3)).isdigit() else 3,
                         "topicos": topicos})
    if erros:
        return None, erros[:10]
    return {"objetivo": objetivo, "tipo": str(dados.get("tipo", "Concurso")), "data_prova": data_prova.isoformat(),
            "banca": str(dados.get("banca", "")), "materias": materias}, []

def pesos_das_materias(materias, ajustes):
    """Peso de cada matéria = pontos x fator de prioridade x fator de conhecimento (redação fica de fora)."""
    pesos = {}
    for m in materias:
        if m["tipo"] == "redacao":
            continue
        aj = ajustes.get(m["nome"], {})
        prio = aj.get("prioridade", m["prioridade"])
        conh = int(aj.get("conhecimento", m["conhecimento"]))
        pesos[m["nome"]] = m["pontos"] * FATOR_PRIORIDADE[prio] * FATOR_CONHECIMENTO[conh]
    return pesos

def _distribuir_topicos(topicos, n_sessoes):
    """Divide os tópicos (em ordem) pelas sessões de uma matéria. Tópicos de prioridade Alta ganham mais sessões."""
    if n_sessoes <= 0 or not topicos:
        return []
    pesos = [PESO_TOPICO[t["prioridade"]] for t in topicos]
    if n_sessoes >= len(topicos):
        extras = n_sessoes - len(topicos)
        qtd = [1] * len(topicos)
        total_p = sum(pesos)
        for i in range(len(topicos)):
            qtd[i] += int(extras * pesos[i] / total_p)
        resto = n_sessoes - sum(qtd)
        for i in sorted(range(len(topicos)), key=lambda k: -pesos[k])[:resto]:
            qtd[i] += 1
        rotulos = []
        for t, q in zip(topicos, qtd):
            for k in range(q):
                if q == 1:
                    rotulos.append(t["nome"])
                elif k == q - 1:
                    rotulos.append(f"{t['nome']} (questões)")
                else:
                    rotulos.append(f"{t['nome']} (parte {k + 1})")
        return rotulos
    # menos sessões que tópicos: agrupa tópicos vizinhos, equilibrando o peso
    alvo = sum(pesos) / n_sessoes
    grupos, atual, acum = [], [], 0.0
    for i, t in enumerate(topicos):
        atual.append(t["nome"])
        acum += pesos[i]
        faltam_topicos = len(topicos) - i - 1
        faltam_grupos = n_sessoes - len(grupos) - 1
        if (acum >= alvo and faltam_grupos > 0) or faltam_topicos == faltam_grupos:
            if faltam_grupos > 0:
                grupos.append(" | ".join(atual))
                atual, acum = [], 0.0
    if atual:
        grupos.append(" | ".join(atual))
    return grupos

def gerar_cronograma_do_edital(edital, ajustes, inicio_crono, horas_dia, pct_revisao=0.15, com_simulados=True, primeiro_dia=None):
    """Monta os blocos (semana, dia, ordem, bloco, minutos, matéria, tópico) até a véspera da prova."""
    data_prova = datetime.date.fromisoformat(edital["data_prova"])
    materias = {m["nome"]: m for m in edital["materias"]}
    redacao = [m["nome"] for m in edital["materias"] if m["tipo"] == "redacao"]
    pesos = pesos_das_materias(edital["materias"], ajustes)
    soma_pesos = sum(pesos.values())
    if soma_pesos <= 0:
        return []
    cota = {n: p / soma_pesos for n, p in pesos.items()}
    prioridade_de = {m["nome"]: ajustes.get(m["nome"], {}).get("prioridade", m["prioridade"]) for m in edital["materias"]}
    minutos_dia = int(round(horas_dia * 60))

    dias = []
    d = inicio_crono
    while d < data_prova:
        if d.weekday() < 5 and (primeiro_dia is None or d >= primeiro_dia):
            dias.append(d)
        d += datetime.timedelta(days=1)
    if not dias:
        return []
    n_semanas = (dias[-1] - inicio_crono).days // 7 + 1
    sem_revisao = 0 if n_semanas < 4 else max(1, round(n_semanas * pct_revisao))
    primeira_revisao = n_semanas - sem_revisao + 1
    ultimo_dia_semana = {}
    for d in dias:
        ultimo_dia_semana[(d - inicio_crono).days // 7 + 1] = d
    dias_simulado = set()
    if com_simulados and sem_revisao >= 2:
        for s in range(primeira_revisao, n_semanas):
            dias_simulado.add(ultimo_dia_semana[s])

    # 1ª passada: decide a matéria de cada bloco pelo método do maior "atraso" em relação à cota
    atribuido = {n: 0 for n in pesos}
    total_atrib = 0
    blocos = []  # (semana, dia, ordem, bloco, minutos, matéria, fase)
    for d in dias:
        semana, dia = (d - inicio_crono).days // 7 + 1, d.weekday()
        fase = "revisao" if semana >= primeira_revisao else "conteudo"
        if d in dias_simulado:
            blocos.append((semana, dia, 1, "Simulado", min(minutos_dia, 300), "Simulados", "simulado"))
            continue
        rev = 30 if minutos_dia >= 120 else 0
        red = 0
        if redacao and d == ultimo_dia_semana[semana] and minutos_dia - rev >= 120:
            red = 90
        conteudo = minutos_dia - rev - red
        if conteudo >= 150:
            a = min(120, int(-(-conteudo * 0.55 // 30) * 30))
            partes = [a, conteudo - a]
        else:
            partes = [conteudo] if conteudo > 0 else []
        ordem, usadas_hoje = 1, set()
        for i, mins in enumerate(partes):
            candidatas = [n for n in pesos if n not in usadas_hoje] or list(pesos)
            if i == 0 and len(partes) > 1:  # o bloco longo do dia vai para uma matéria de prioridade Alta
                altas = [n for n in candidatas if prioridade_de.get(n) == "Alta"]
                candidatas = altas or candidatas
            escolhida = max(candidatas, key=lambda n: (cota[n] * (total_atrib + mins) - atribuido[n], pesos[n]))
            atribuido[escolhida] += mins
            total_atrib += mins
            usadas_hoje.add(escolhida)
            blocos.append((semana, dia, ordem, f"Bloco {i + 1}", mins, escolhida, fase))
            ordem += 1
        if red:
            blocos.append((semana, dia, ordem, "Redação", red, redacao[0], "redacao"))
            ordem += 1
        if rev:
            texto_rev = "Revisão da semana" if d == ultimo_dia_semana[semana] else "Caderno de erros"
            blocos.append((semana, dia, ordem, "Revisão", rev, "Revisão", texto_rev))

    # 2ª passada: coloca os tópicos de cada matéria, em ordem, nas sessões da fase de conteúdo
    sessoes = {}
    for idx, b in enumerate(blocos):
        if b[6] == "conteudo":
            sessoes.setdefault(b[5], []).append(idx)
    rotulos = {}
    for nome, idxs in sessoes.items():
        for idx, rot in zip(idxs, _distribuir_topicos(materias[nome]["topicos"], len(idxs))):
            rotulos[idx] = rot
    itens = []
    for idx, (semana, dia, ordem, bloco, mins, materia, fase) in enumerate(blocos):
        if fase == "conteudo":
            topico = rotulos.get(idx, "Questões e revisão")
        elif fase == "revisao":
            topico = "Revisão geral + questões"
        elif fase == "simulado":
            topico = "Simulado completo + redação"
        elif fase == "redacao":
            topico = "Redação semanal (cronometrada)"
        else:
            topico = fase
        itens.append((semana, dia, ordem, bloco, mins, materia, topico))
    return itens

def salvar_edital(conn, edital, ajustes=None):
    import json
    c = conn.cursor()
    c.execute("SELECT id, ajustes FROM editais WHERE nome = ?", (edital["objetivo"],))
    res = c.fetchone()
    if res:
        c.execute("UPDATE editais SET conteudo = ? WHERE id = ?", (json.dumps(edital, ensure_ascii=False), res[0]))
    else:
        c.execute("INSERT INTO editais (nome, conteudo, ajustes) VALUES (?, ?, ?)",
                  (edital["objetivo"], json.dumps(edital, ensure_ascii=False), json.dumps(ajustes or {}, ensure_ascii=False)))
    conn.commit()

# -----------------------------------------------------------------------------
# NOVO: SIMULADO SÓ COM O QUE JÁ FOI ESTUDADO
# -----------------------------------------------------------------------------
import re as _re
MATERIAS_FORA_DO_SIMULADO = {"Revisão", "Simulados", "Redação"}
TOPICOS_GENERICOS = ("caderno de erros", "revisão da semana", "revisão geral", "revisão leve", "redação semanal",
                     "simulado", "questões e revisão", "só lei seca", "revisão (semana", "redação (semana")

def limpar_nome_topico(nome):
    """Tira o prefixo do cronograma ('S01 Seg 12/10 · ') e marcas como '(parte 2)', '(questões)', 'Lei seca: '."""
    t = str(nome).split(" · ", 1)[-1].strip()
    t = _re.sub(r"\s*\((parte \d+|questões)\)\s*$", "", t, flags=_re.IGNORECASE)
    t = _re.sub(r"^(Lei seca|Continuação):\s*", "", t, flags=_re.IGNORECASE)
    return t.strip()

def assuntos_estudados(conn, meta_id, incluir_parciais=True):
    """Devolve {matéria: [assuntos estudados, sem repetição, na ordem em que foram estudados]}."""
    status = ("Concluído", "Parcial") if incluir_parciais else ("Concluído",)
    marcadores = ",".join("?" * len(status))
    df = pd.read_sql_query(f"""
        SELECT m.nome as materia, t.nome as topico
        FROM topicos t JOIN materias m ON t.materia_id = m.id
        WHERE m.meta_id = ? AND t.status IN ({marcadores})
        ORDER BY COALESCE(t.semana, 0), COALESCE(t.dia, 0), COALESCE(t.ordem, 0), t.id
    """, conn, params=(int(meta_id), *status))
    resultado = {}
    for _, r in df.iterrows():
        if r["materia"] in MATERIAS_FORA_DO_SIMULADO:
            continue
        assunto = limpar_nome_topico(r["topico"])
        if not assunto or any(g in assunto.lower() for g in TOPICOS_GENERICOS):
            continue
        partes = [a.strip() for a in assunto.split(" | ") if a.strip()]
        lista = resultado.setdefault(r["materia"], [])
        for a in partes:
            if a not in lista:
                lista.append(a)
    return {m: l for m, l in resultado.items() if l}

def distribuir_questoes(materias, pesos, total):
    """Reparte o total de questões pelas matérias estudadas, proporcional ao peso; cada matéria recebe ao menos 1."""
    if not materias:
        return {}
    total = max(total, len(materias))
    soma = sum(pesos.get(m, 1.0) for m in materias)
    base = {m: max(1, int(total * pesos.get(m, 1.0) / soma)) for m in materias}
    sobra = total - sum(base.values())
    restos = sorted(materias, key=lambda m: -(total * pesos.get(m, 1.0) / soma - int(total * pesos.get(m, 1.0) / soma)))
    i = 0
    while sobra > 0:
        base[restos[i % len(restos)]] += 1
        sobra -= 1
        i += 1
    while sobra < 0:
        maior = max(base, key=base.get)
        if base[maior] <= 1:
            break
        base[maior] -= 1
        sobra += 1
    return base

# -----------------------------------------------------------------------------
# NOVO: ORIENTAÇÕES DE ESTUDO POR BLOCO (artigos, foco e divisão do tempo)
# -----------------------------------------------------------------------------
def topico_sem_prefixo(nome):
    return str(nome).split(" · ", 1)[-1].strip()

def buscar_orientacao(conn, materia, nome_topico):
    """Procura a orientação do bloco: primeiro pelo tópico exato, depois pelo assunto 'limpo'."""
    c = conn.cursor()
    exato = topico_sem_prefixo(nome_topico)
    c.execute("SELECT texto FROM orientacoes WHERE materia = ? AND topico = ?", (materia, exato))
    res = c.fetchone()
    if res:
        return res[0]
    limpo = limpar_nome_topico(nome_topico)
    c.execute("SELECT topico, texto FROM orientacoes WHERE materia = ?", (materia,))
    for top, txt in c.fetchall():
        if limpar_nome_topico(top) == limpo:
            return txt
    return ""

def salvar_orientacao(conn, materia, topico, texto):
    c = conn.cursor()
    # Guarda como 'usuario': a orientação padrão do app nunca volta por cima da sua
    # (se você apagar o texto, fica vazio e a padrão não reaparece)
    c.execute("INSERT OR REPLACE INTO orientacoes (materia, topico, texto, origem) VALUES (?, ?, ?, 'usuario')",
              (materia, topico_sem_prefixo(topico), texto.strip()))
    conn.commit()

def ler_arquivo_orientacoes(dados):
    """Confere o arquivo de orientações. Retorna (lista de (matéria, tópico, texto), erros)."""
    itens, erros = [], []
    lista = dados.get("orientacoes")
    if not isinstance(lista, list) or not lista:
        return [], ["Falta a lista 'orientacoes'."]
    for n, o in enumerate(lista, start=1):
        try:
            mat, top, txt = str(o["materia"]).strip(), str(o["topico"]).strip(), str(o["texto"]).strip()
        except (KeyError, TypeError):
            erros.append(f"Orientação nº {n}: falta matéria, tópico ou texto.")
            continue
        if not (mat and top and txt):
            erros.append(f"Orientação nº {n}: matéria, tópico ou texto vazio.")
            continue
        itens.append((mat, topico_sem_prefixo(top), txt))
    return (itens, []) if not erros else ([], erros[:10])

def total_semanas(meta_id, conn):
    c = conn.cursor()
    c.execute("""SELECT MAX(t.semana) FROM topicos t JOIN materias m ON t.materia_id = m.id
                 WHERE m.meta_id = ?""", (int(meta_id),))
    res = c.fetchone()[0]
    return int(res) if res else 0

def semana_e_dia_de_hoje(meta_id):
    """Devolve (semana, dia) de hoje no cronograma. dia = 0..6 (5 e 6 = fim de semana)."""
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    hoje = hoje_local()
    return (hoje - inicio).days // 7 + 1, hoje.weekday()

def meta_tem_cronograma(meta_id, conn):
    c = conn.cursor()
    c.execute("""SELECT COUNT(*) FROM topicos t JOIN materias m ON t.materia_id = m.id
                 WHERE m.meta_id = ? AND t.semana IS NOT NULL""", (int(meta_id),))
    return c.fetchone()[0] > 0

def salvar_status_topico(conn, topico_id, status, minutos=None):
    teoria = 1 if status in ("Parcial", "Concluído") else 0
    resumo = 1 if status == "Concluído" else 0
    c = conn.cursor()
    if minutos is None:
        c.execute("UPDATE topicos SET status = ?, teoria = ?, resumo = MAX(resumo, ?) WHERE id = ?",
                  (status, teoria, resumo, int(topico_id)))
    else:
        antes = c.execute("SELECT COALESCE(minutos_estudados, 0) FROM topicos WHERE id = ?", (int(topico_id),)).fetchone()
        delta = int(minutos) - (int(antes[0]) if antes else 0)
        c.execute("UPDATE topicos SET status = ?, teoria = ?, resumo = MAX(resumo, ?), minutos_estudados = ? WHERE id = ?",
                  (status, teoria, resumo, int(minutos), int(topico_id)))
        if delta != 0:  # guarda QUANDO você estudou (para o calendário e as horas por semana)
            c.execute("INSERT INTO sessoes (data, topico_id, minutos, origem) VALUES (?, ?, ?, 'app')",
                      (hoje_local().isoformat(), int(topico_id), delta))
    if status == "Concluído":  # NOVO: bloco concluído não deixa cronômetro ligado para trás
        c.execute("DELETE FROM cronometro_estado WHERE topico_id = ?", (int(topico_id),))
    conn.commit()

# -----------------------------------------------------------------------------
# INTERFACE PRINCIPAL
# -----------------------------------------------------------------------------
st.title("🛡️ Sistema Unificado de Gestão de Estudos")


# -----------------------------------------------------------------------------
# NOVO (11/11/2026): REGISTRO DE BATERIA COM VÁRIOS TÓPICOS
# Ex.: caderno do Estatuto, arts. 1º a 48 (vários assuntos na mesma bateria).
# Marca os assuntos cobrados e informa só o TOTAL de questões e erros: grava UM registro
# com a lista de assuntos (o desempenho da MATÉRIA fica exato).
# -----------------------------------------------------------------------------
# ======================= SIMULADOS (16/11/2026) =======================
def ler_resultado_simulado(texto):
    """Lê o texto do botão 'Copiar resultado' do simulado.
    Devolve dict: nome, data, minutos, total, itens=[{m, a, ac, resp, cac, cresp, hac, hresp}]."""
    import json as _js
    m = _re.search(r"#DADOS-APP#\s*(\{.*\})\s*$", texto.strip(), flags=_re.S)
    if m:
        try:
            d = _js.loads(m.group(1))
            if d.get("itens"):
                return d
        except Exception:
            pass
    nome = "Simulado"
    m = _re.search(r"RESULTADO\s*[–-]\s*(.+?)\s*\(feito em", texto)
    if m:
        nome = m.group(1).strip()
    itens, na_secao = [], False
    for bruta in texto.splitlines():
        lin = bruta.strip()
        if lin.upper().startswith("POR ASSUNTO"):
            na_secao = True
            continue
        if na_secao and (lin.lower().startswith("questões erradas") or lin.upper().startswith("CERTEZA")):
            break
        if not na_secao or not lin.startswith("•"):
            continue
        r = _re.match(r"^•\s*(.+?)\s+[–-]\s+(.+):\s*(\d+)\s*/\s*(\d+)\s*(\([^)]*\))?\s*$", lin)
        if r:
            itens.append({"m": r.group(1).strip(), "a": r.group(2).strip(), "ac": int(r.group(3)), "resp": int(r.group(4))})
    return {"nome": nome, "data": None, "minutos": None, "total": None, "itens": itens}


def mapa_assuntos_topicos(conn, meta_id):
    """{matéria: {assunto: topico_id}}, com o 1º bloco estudado de cada assunto (ou o 1º bloco, se nenhum foi estudado)."""
    df = pd.read_sql_query("""
        SELECT m.nome AS materia, t.id, t.nome AS topico, t.status
        FROM topicos t JOIN materias m ON t.materia_id = m.id
        WHERE m.meta_id = ?
        ORDER BY CASE WHEN t.status IN ('Concluído', 'Parcial') THEN 0 ELSE 1 END,
                 COALESCE(t.semana, 0), COALESCE(t.dia, 0), COALESCE(t.ordem, 0), t.id
    """, conn, params=(int(meta_id),))
    mapa = {}
    for _, r in df.iterrows():
        base = limpar_nome_topico(r["topico"])
        for a in [x.strip() for x in base.split(" | ") if x.strip()]:
            mapa.setdefault(r["materia"], {}).setdefault(a, int(r["id"]))
    return mapa


def importar_simulado_ui(conn, meta_id):
    ver = st.session_state.get("imp_ver", 0)
    st.write("Termine o simulado, toque em **📋 Copiar resultado** e cole o texto aqui. "
             "O resultado fica guardado **à parte** das questões do dia a dia, em 🏁 Simulados.")
    texto = st.text_area("1️⃣ Cole aqui o resultado do simulado", height=160, key=f"imp_txt_{ver}",
                         placeholder="RESULTADO – Simulado 1 CFO CBMPE 2027 (feito em ...)")
    st.markdown(f"<style>.st-key-imp_ler_{ver} button{{background:#16a34a;border-color:#16a34a;color:#fff}}"
                f".st-key-imp_ler_{ver} button:hover{{background:#15803d;border-color:#15803d;color:#fff}}</style>",
                unsafe_allow_html=True)
    if st.button("2️⃣ ✅ Ler resultado colado", key=f"imp_ler_{ver}", width="stretch"):
        if texto.strip():
            st.session_state[f"imp_lido_{ver}"] = texto
        else:
            st.warning("A caixa está vazia. Cole o resultado primeiro e toque de novo no botão verde.")
    lido = st.session_state.get(f"imp_lido_{ver}")
    if not lido:
        st.caption("Depois de colar, toque no botão verde para o app ler o resultado.")
        return
    if lido != texto:
        st.warning("Você mudou o texto depois de ler. Toque de novo no botão verde para o app ler a versão nova.")
        return
    d = ler_resultado_simulado(texto)
    itens = [i for i in d.get("itens", []) if int(i.get("resp", 0)) > 0]
    if not itens:
        st.warning("Não encontrei a parte “POR ASSUNTO” com acertos. Confira se colou o texto inteiro do botão "
                   "“Copiar resultado” e se respondeu pelo menos uma questão.")
        return
    if _re.match(r"\s*caderno", str(d.get("nome") or ""), _re.I):
        st.error("Este resultado é de um **caderno** (questões do dia a dia), não de simulado. Para não misturar, "
                 "lance em 📝 Questões → 📥 Colar resultado do quiz, ou no próprio bloco. Nada foi salvo aqui.")
        return
    nome = st.text_input("Nome do simulado", value=d.get("nome") or "Simulado", key=f"imp_nome_{ver}")
    mapa = mapa_assuntos_topicos(conn, meta_id)
    st.markdown("**Confira antes de salvar:**")
    plano = []
    for k, it in enumerate(itens):
        mat, ass, ac, resp = it["m"], it["a"], int(it["ac"]), int(it["resp"])
        opcoes = mapa.get(mat, {})
        tid = opcoes.get(ass)
        if tid:
            st.write(f"✅ **{mat}** – {ass}: {ac}/{resp}")
        elif opcoes:
            esc = st.selectbox(f"❓ “{ass}” ({mat}, {ac}/{resp}) não bateu com um tópico. Ligar a qual? "
                               "(o resultado entra mesmo sem ligar)", ["— sem tópico —"] + list(opcoes), key=f"imp_sel_{ver}_{k}")
            tid = opcoes.get(esc)
        else:
            st.write(f"⚠️ **{mat}** – {ass}: {ac}/{resp} (matéria não encontrada neste objetivo; entra sem tópico)")
        plano.append((mat, ass, tid, ac, resp, it.get("cac"), it.get("cresp"), it.get("hac"), it.get("hresp")))
    tot_a, tot_r = sum(p[3] for p in plano), sum(p[4] for p in plano)
    st.info(f"**{nome}**: {tot_a} acertos em {tot_r} questões respondidas ({round(100 * tot_a / tot_r)}%)"
            + (f" · {d['minutos']} min" if d.get("minutos") else ""))
    ja = conn.execute("SELECT COUNT(*) FROM simulados WHERE meta_id = ? AND nome = ?", (int(meta_id), nome.strip())).fetchone()[0]
    repetir = True
    if ja:
        repetir = st.checkbox(f"Já existe um simulado chamado “{nome.strip()}”. Marque para salvar de novo mesmo assim.",
                              key=f"imp_rep_{ver}")
    if st.button("📥 Salvar simulado", type="primary", key=f"imp_ok_{ver}", disabled=not repetir):
        try:
            data_s = d.get("data") or hoje_local().isoformat()
            cur = conn.execute("INSERT INTO simulados (meta_id, nome, data, total_questoes, minutos, criado_em) VALUES (?,?,?,?,?,?)",
                               (int(meta_id), nome.strip(), data_s, d.get("total"), d.get("minutos"),
                                datetime.datetime.now().isoformat(timespec="seconds")))
            sid = cur.lastrowid
            for mat, ass, tid, ac, resp, cac, cresp, hac, hresp in plano:
                conn.execute("""INSERT INTO simulado_itens (simulado_id, materia, assunto, topico_id, acertos, respondidas,
                                certeza_acertos, certeza_resp, chute_acertos, chute_resp) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                             (sid, mat, ass, tid, ac, resp, cac, cresp, hac, hresp))
            conn.commit()
            conf = conn.execute("SELECT COUNT(*), SUM(acertos), SUM(respondidas) FROM simulado_itens WHERE simulado_id = ?", (sid,)).fetchone()
            if conf[0] == len(plano):
                st.session_state["imp_ver"] = ver + 1
                n_err = guardar_erros(conn, meta_id, d, "simulado")
                avisar(f"Simulado salvo e conferido: {conf[1]} acertos em {conf[2]} questões. Veja a análise em 🏁 Simulados."
                       + (f" 📕 {n_err} questão(ões) erradas foram para o caderno de erros." if n_err else ""))
            else:
                avisar("O app não encontrou todos os itens ao conferir. Tente de novo.", "error")
        except Exception as ex:
            avisar(f"NÃO foi salvo. Erro: {ex}", "error")
        st.rerun()


SIM_TOTAL = "Total (sem divisão por matéria)"   # NOVO (29/12/2026): simulado de outro lugar lançado só pelo total

def dados_simulados(conn, meta_id, com_total=False):
    """(simulados, itens) do objetivo, em ordem cronológica. com_total=False tira as linhas de simulados
    lançados só pelo total (não têm matéria nem assunto)."""
    sims = pd.read_sql_query("SELECT * FROM simulados WHERE meta_id = ? ORDER BY data, id", conn, params=(int(meta_id),))
    if sims.empty:
        return sims, pd.DataFrame()
    marca = ",".join("?" * len(sims))
    itens = pd.read_sql_query(f"SELECT * FROM simulado_itens WHERE simulado_id IN ({marca})", conn,
                              params=[int(x) for x in sims["id"]])
    if not com_total and not itens.empty:
        itens = itens[itens["materia"] != SIM_TOTAL].reset_index(drop=True)
    return sims, itens

def lancar_simulado_total_ui(conn, meta_id):
    """Simulado feito fora do app (Estratégia, QConcursos, papel...): só total de acertos e erros."""
    v = st.session_state.get("simtot_ver", 0)
    st.caption("Para simulados feitos fora do app: basta o total. Ele entra na evolução e no acerto geral dos simulados; "
               "como não tem divisão por matéria, não entra nas tabelas por matéria nem por assunto.")
    c1, c2 = st.columns([2, 1])
    nome = c1.text_input("Nome do simulado", value=f"Simulado Estratégia {hoje_local():%d/%m}", key=f"simtot_nome_{v}")
    data = c2.date_input("Data", value=hoje_local(), format="DD/MM/YYYY", key=f"simtot_data_{v}")
    c3, c4, c5 = st.columns(3)
    ac = c3.number_input("✅ Acertos", min_value=0, max_value=500, step=1, key=f"simtot_ac_{v}")
    er = c4.number_input("❌ Erros", min_value=0, max_value=500, step=1, key=f"simtot_er_{v}")
    mi = c5.number_input("⏱️ Tempo (min, opcional)", min_value=0, max_value=600, step=5, key=f"simtot_min_{v}")
    if ac + er > 0:
        st.caption(f"Total: {ac + er} questões · acerto de {ac / (ac + er):.0%}")
    if st.button("💾 Salvar simulado", key=f"simtot_btn_{v}", disabled=(ac + er == 0)):
        try:
            c = conn.execute("INSERT INTO simulados (meta_id, nome, data, total_questoes, minutos, criado_em) VALUES (?,?,?,?,?,?)",
                             (int(meta_id), nome.strip() or "Simulado", data.isoformat(), int(ac + er), int(mi) or None,
                              datetime.datetime.now().isoformat(timespec="seconds")))
            conn.execute("INSERT INTO simulado_itens (simulado_id, materia, assunto, acertos, respondidas) VALUES (?,?,?,?,?)",
                         (c.lastrowid, SIM_TOTAL, "", int(ac), int(ac + er)))
            conn.commit()
            avisar(f"Simulado salvo: {ac} acertos em {ac + er} questões ({ac / (ac + er):.0%}).")
            st.session_state["simtot_ver"] = v + 1
        except Exception as e:
            avisar(f"NÃO foi salvo. Erro: {e}", "error")
        st.rerun()


def registrar_bateria_mista(conn, df_top, materia_nome, meta_id=None, min_cron=0):
    ver = st.session_state.get("mx_ver", 0)
    # um item por ASSUNTO (junta "Continuação:" e "Lei seca:" do mesmo assunto; grava no 1º bloco dele)
    ids = {}
    for n, tid in zip(df_top['nome'], df_top['id']):
        base = topico_sem_prefixo(n)
        for pre in ("Continuação: ", "Lei seca: "):
            if base.startswith(pre):
                base = base[len(pre):]
        ids.setdefault(base, tid)
    nomes = list(ids)
    escolhidos = st.multiselect("Marque TODOS os tópicos que caíram na bateria", nomes, key=f"mx_tops_{ver}",
                                placeholder="Toque aqui e vá marcando os assuntos")
    nome_bat = st.text_input("Nome da bateria (opcional)", key=f"mx_nome_{ver}",
                             placeholder="Ex.: Caderno Estatuto arts. 1º a 48")
    if not escolhidos:
        st.info("Marque pelo menos um tópico para lançar o resultado.")
    else:
        linhas = []  # (topico_id, acertos, erros, assuntos)
        erro_txt = ""
        c1, c2 = st.columns(2)
        q = c1.number_input("Questões feitas (total)", min_value=0, max_value=1000, step=1, key=f"mx_q_{ver}")
        e = c2.number_input("Erros (total)", min_value=0, max_value=1000, step=1, key=f"mx_e_{ver}")
        min_q = st.number_input("⏱️ Minutos resolvendo (entra no seu tempo de estudo de hoje)", min_value=0,
                                max_value=600, value=int(min_cron), step=5, key=f"mx_min_{ver}")
        if e > q:
            erro_txt = "Há mais erros do que questões."
        if q > 0:
            assuntos = " | ".join(escolhidos)
            linhas.append((int(ids[escolhidos[0]]), int(q - e), int(e), assuntos))
            if e <= q:
                st.write(f"**{q} questões · {e} erros · {round(100 * (q - e) / q)}% de acerto** em {len(escolhidos)} assunto(s)")
        if erro_txt:
            st.warning(erro_txt)
        if st.button("💾 Salvar bateria", type="primary", key=f"mx_salvar_{ver}"):
            if erro_txt:
                avisar("Nada foi salvo: " + erro_txt, "error")
            elif not linhas:
                avisar("Nada foi salvo: informe quantas questões fez.", "warning")
            else:
                try:
                    lote = datetime.datetime.now().strftime("%Y%m%d%H%M%S%f")
                    hoje_txt = hoje_local().isoformat()
                    for tid, a, e, assuntos in linhas:
                        conn.execute("INSERT INTO exercicios (data, topico_id, acertos, erros, lote, bateria, assuntos) "
                                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                     (hoje_txt, tid, int(a), int(e), lote, nome_bat.strip() or None, assuntos))
                    conn.commit()
                    conf = conn.execute("SELECT COUNT(*), SUM(acertos), SUM(erros) FROM exercicios WHERE lote = ?",
                                        (lote,)).fetchone()
                    if conf[0] == len(linhas):
                        tot = conf[1] + conf[2]
                        st.session_state["mx_ver"] = ver + 1  # limpa o formulário
                        m_ok = (gravar_tempo_questoes(conn, meta_id, linhas[0][0], min_q, f"lote:{lote}")
                                if meta_id is not None else 0)
                        avisar(f"Bateria salva e conferida: {conf[1]} acertos e {conf[2]} erros "
                               f"({round(100 * conf[1] / tot)}%) em {len(escolhidos)} tópico(s)"
                               + (f" · ⏱️ {m_ok} min somados ao seu estudo de hoje." if m_ok else "."))
                    else:
                        avisar("O app não encontrou todos os registros ao conferir. Tente de novo.", "error")
                except Exception as ex:
                    avisar(f"NÃO foi salvo. Erro: {ex}", "error")
            st.rerun()

    # histórico das baterias desta matéria
    st.markdown("#### 📚 Baterias mistas lançadas nesta matéria")
    tids = [int(x) for x in df_top['id']]
    marca = ",".join("?" * len(tids))
    df_b = pd.read_sql_query(f"""SELECT e.lote, e.data, e.bateria, e.assuntos, t.nome AS topico, e.acertos, e.erros
                                 FROM exercicios e JOIN topicos t ON e.topico_id = t.id
                                 WHERE e.lote IS NOT NULL AND e.detalhes IS NULL AND e.topico_id IN ({marca})
                                 ORDER BY e.id DESC""",
                             conn, params=tids)
    if df_b.empty:
        st.caption("Nenhuma bateria mista lançada ainda nesta matéria.")
        return
    for lote, g in df_b.groupby("lote", sort=False):
        a, e = int(g["acertos"].sum()), int(g["erros"].sum())
        nome = g["bateria"].iloc[0] or "Bateria sem nome"
        data_txt = pd.to_datetime(g["data"].iloc[0]).strftime("%d/%m/%Y")
        with st.expander(f"{data_txt} · {nome} · {a + e} questões · {round(100 * a / max(1, a + e))}% de acerto"):
            if g["assuntos"].iloc[0]:
                st.write("**Assuntos cobrados:**")
                st.write("\n".join(f"- {x}" for x in str(g["assuntos"].iloc[0]).split(" | ")))
            else:
                st.dataframe(pd.DataFrame({"Tópico": g["topico"].map(topico_sem_prefixo),
                                           "Acertos": g["acertos"], "Erros": g["erros"]}),
                             hide_index=True, use_container_width=True)
            if st.checkbox("Quero apagar esta bateria inteira", key=f"mx_conf_{lote}") and \
               st.button("🗑️ Apagar bateria", key=f"mx_del_{lote}"):
                try:
                    conn.execute("DELETE FROM exercicios WHERE lote = ?", (lote,))
                    conn.execute("DELETE FROM sessoes WHERE ref = ?", (f"lote:{lote}",))
                    conn.commit()
                    avisar("Bateria apagada.")
                except Exception as ex:
                    avisar(f"NÃO foi apagada. Erro: {ex}", "error")
                st.rerun()


# -----------------------------------------------------------------------------
# NOVO (01/12/2026): COLAR O RESULTADO DO CADERNO EM QUIZ
# O caderno agora é um quiz (como o simulado). O texto do botão "Copiar resultado" traz acertos por
# assunto, questões erradas, certeza/chute e tempo. Aqui ele vira UM registro de questões do tópico
# (fica junto das questões do dia a dia, separado dos simulados), com os detalhes guardados.
# -----------------------------------------------------------------------------
def _palavras(txt):
    txt = _re.sub(r"[^a-zà-ú0-9 ]", " ", str(txt).lower())
    return {w for w in txt.split() if len(w) > 3 and w not in ("caderno", "bloco", "direito", "administrativo",
                                                                "constitucional", "questões", "resultado")}


def importar_caderno_ui(conn, meta_id, df_top, chave, topico_fixo=None, materia_nome=None):
    """Quadro para colar o resultado do quiz do caderno. df_top: tópicos possíveis (id, nome)."""
    import json as _js
    ver = st.session_state.get(f"cadimp_ver_{chave}", 0)
    st.write("Termine o quiz do caderno, toque em **📋 Copiar resultado** e cole o texto aqui. "
             "Ele entra nas questões do dia a dia deste assunto (os simulados continuam à parte).")
    texto = st.text_area("1️⃣ Cole aqui o resultado do caderno", height=150, key=f"cadimp_txt_{chave}_{ver}",
                         placeholder="RESULTADO – Caderno ... (feito em ...)")
    st.markdown(f"<style>.st-key-cadimp_ler_{chave}_{ver} button{{background:#16a34a;border-color:#16a34a;color:#fff}}</style>",
                unsafe_allow_html=True)
    if st.button("2️⃣ ✅ Ler resultado colado", key=f"cadimp_ler_{chave}_{ver}", width="stretch"):
        if texto.strip():
            st.session_state[f"cadimp_lido_{chave}_{ver}"] = texto
        else:
            st.warning("A caixa está vazia. Cole o resultado primeiro e toque de novo no botão verde.")
    lido = st.session_state.get(f"cadimp_lido_{chave}_{ver}")
    if not lido:
        st.caption("Depois de colar, toque no botão verde para o app ler o resultado.")
        return
    if lido != texto:
        st.warning("Você mudou o texto depois de ler. Toque de novo no botão verde.")
        return
    d = ler_resultado_simulado(texto)
    itens = [i for i in d.get("itens", []) if int(i.get("resp", 0)) > 0]
    if not itens:
        st.warning("Não encontrei os acertos por assunto. Confira se colou o texto inteiro do botão "
                   "“Copiar resultado” e se respondeu pelo menos uma questão.")
        return
    nome = d.get("nome") or "Caderno"
    if _re.search(r"simulado", nome, _re.I):
        st.error("Este resultado é de um **simulado**, e simulado não se mistura com as questões do dia a dia. "
                 "Lance em 🏁 Simulados → 📥 Resultados. Nada foi salvo aqui.")
        return
    mats = sorted({i.get("m", "") for i in itens})
    if materia_nome and mats and materia_nome not in mats:
        st.warning(f"O resultado é de **{', '.join(mats)}**, mas a matéria escolhida aqui é **{materia_nome}**. "
                   "Confira a matéria antes de salvar.")
    ac = sum(int(i["ac"]) for i in itens); resp = sum(int(i["resp"]) for i in itens); er = resp - ac
    cac = sum(int(i.get("cac", 0)) for i in itens); cresp = sum(int(i.get("cresp", 0)) for i in itens)
    hac = sum(int(i.get("hac", 0)) for i in itens); hresp = sum(int(i.get("hresp", 0)) for i in itens)
    m_err = _re.search(r"Questões erradas:\s*(.+)", texto)
    erradas = m_err.group(1).strip() if m_err else ""
    minutos = d.get("minutos")
    if not minutos:
        m_min = _re.search(r"\((\d+)\s*min\)", texto)
        minutos = int(m_min.group(1)) if m_min else 0
    # tópico
    if topico_fixo is not None:
        tid = int(topico_fixo)
        st.markdown(f"**Tópico:** {topico_sem_prefixo(df_top[df_top['id'] == tid]['nome'].iloc[0]) if (df_top['id'] == tid).any() else ''}")
    else:
        alvo = _palavras(nome)
        nomes = df_top["nome"].tolist()
        notas = [len(alvo & _palavras(n)) for n in nomes]
        ini = max(range(len(nomes)), key=lambda k: notas[k]) if nomes else 0
        escolha = st.selectbox("3️⃣ Tópico (o app sugeriu pelo nome do caderno; confira)", nomes, index=ini,
                               key=f"cadimp_top_{chave}_{ver}")
        tid = int(df_top[df_top["nome"] == escolha]["id"].values[0])
    st.markdown("**Confira antes de salvar:**")
    st.write(f"**{nome}** · {resp} questões · {ac} acertos · {er} erros · **{round(100 * ac / resp)}%**")
    st.dataframe(pd.DataFrame({"Assunto": [i["a"] for i in itens], "Acertos": [f"{i['ac']}/{i['resp']}" for i in itens],
                               "%": [f"{round(100 * int(i['ac']) / int(i['resp']))}%" for i in itens]}),
                 hide_index=True, use_container_width=True)
    extras = []
    if cresp: extras.append(f"✅ com certeza: {cac}/{cresp} ({round(100 * cac / cresp)}%)")
    if hresp: extras.append(f"🎲 chutes certos: {hac} de {hresp}")
    if erradas: extras.append(f"❌ erradas: {erradas}")
    if extras: st.caption(" · ".join(extras))
    _dup = conn.execute("""SELECT data FROM exercicios WHERE detalhes IS NOT NULL AND bateria = ? AND acertos = ?
                           AND erros = ? ORDER BY id DESC LIMIT 1""", (nome, int(ac), int(er))).fetchone()
    if _dup:
        st.warning(f"⚠️ Este mesmo resultado já foi lançado em {_dup[0][8:10]}/{_dup[0][5:7]}. Salvar de novo conta as "
                   "questões em dobro. Só salve se refez o caderno e tirou exatamente a mesma nota.")
        if not st.checkbox("Refiz o caderno: quero salvar mesmo assim", key=f"cadimp_dup_{chave}_{ver}"):
            return
    min_q = st.number_input("⏱️ Minutos resolvendo (veio do cronômetro do quiz; entra no seu estudo de hoje)",
                            min_value=0, max_value=600, value=int(minutos or 0), step=5, key=f"cadimp_min_{chave}_{ver}")
    if st.button("💾 Salvar resultado do caderno", type="primary", key=f"cadimp_salvar_{chave}_{ver}"):
        try:
            lote = datetime.datetime.now().strftime("%Y%m%d%H%M%S%f")
            assuntos = " | ".join(f"{i['a']}: {i['ac']}/{i['resp']}" for i in itens)
            det = _js.dumps({"nome": nome, "itens": itens, "erradas": erradas, "certeza": [cac, cresp],
                             "chute": [hac, hresp], "minutos": int(min_q)}, ensure_ascii=False)
            conn.execute("INSERT INTO exercicios (data, topico_id, acertos, erros, lote, bateria, assuntos, detalhes) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (hoje_local().isoformat(), tid, int(ac), int(er), lote, nome, assuntos, det))
            conn.commit()
            conf = conn.execute("SELECT acertos, erros FROM exercicios WHERE lote = ?", (lote,)).fetchone()
            if conf and conf[0] == ac and conf[1] == er:
                m_ok = gravar_tempo_questoes(conn, meta_id, tid, min_q, f"lote:{lote}") if meta_id is not None else 0
                n_err = guardar_erros(conn, meta_id, d, "caderno") if meta_id is not None else 0
                st.session_state[f"cadimp_ver_{chave}"] = ver + 1
                avisar(f"Caderno salvo e conferido: {ac} acertos e {er} erros ({round(100 * ac / resp)}%)"
                       + (f" · ⏱️ {m_ok} min somados ao seu estudo de hoje" if m_ok else "")
                       + (f" · 📕 {n_err} questão(ões) foram para o caderno de erros." if n_err else "."))
            else:
                avisar("O app não encontrou o registro ao conferir. Tente de novo.", "error")
        except Exception as ex:
            avisar(f"NÃO foi salvo. Erro: {ex}", "error")
        st.rerun()

# -----------------------------------------------------------------------------
# NOVO (01/12/2026): 📕 CADERNO DE ERROS
# O quiz (caderno ou simulado) manda as questões erradas no #DADOS-APP# (lista "erros").
# Cada erro vira uma questão a refazer; sai do caderno depois de 2 acertos em DIAS diferentes.
# A cada vez, as 5 alternativas são EMBARALHADAS (o gabarito acompanha o conteúdo).
# Refazer erros não entra no % geral; serve só à revisão direcionada.
# -----------------------------------------------------------------------------
ERROS_ACERTOS_PARA_SAIR = 2
_REF_ALTERNATIVA = _re.compile(r"(\b(alternativas?|letras?|op[cç][aõ]o?(es)?|itens?)\s+[A-E]\b|\b[A-E]\s*(e|ou)\s*[A-E]\b|"
                               r"\b[A-E]\)\s|todas\s+as\s+(anteriores|alternativas|acima)|nenhuma\s+das\s+"
                               r"(anteriores|alternativas|acima)|\bas\s+anteriores\b)", _re.I)

def _criar_tabelas_erros(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS caderno_erros (
        id INTEGER PRIMARY KEY AUTOINCREMENT, meta_id INTEGER, criado_em TEXT, origem TEXT, fonte_nome TEXT,
        numero INTEGER, chave TEXT UNIQUE, materia TEXT, assunto TEXT, qid TEXT, real INTEGER, origem_q TEXT,
        texto TEXT, enunciado TEXT, alternativas TEXT, correta INTEGER, marcada INTEGER, certeza TEXT,
        comentario TEXT, coment_alts TEXT, fonte TEXT, acertos_seguidos INTEGER DEFAULT 0, ultimo_acerto TEXT,
        tentativas INTEGER DEFAULT 0, status TEXT DEFAULT 'ativa')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS caderno_erros_tent (
        id INTEGER PRIMARY KEY AUTOINCREMENT, erro_id INTEGER, data TEXT, acertou INTEGER, certeza TEXT)""")
    conn.commit()

def guardar_erros(conn, meta_id, d, origem):
    """Grava os erros que vieram no #DADOS-APP#. Devolve quantos entraram (sem duplicar)."""
    import json as _js, hashlib as _hl
    _criar_tabelas_erros(conn)
    n = 0
    for e in (d.get("erros") or []):
        alts = e.get("o") or []
        try:
            g = int(e.get("g"))
        except Exception:
            continue
        if not e.get("e") or len(alts) < 2 or not (0 <= g < len(alts)):
            continue
        chave = _hl.md5(f"{d.get('nome')}|{e.get('n')}|{e.get('e')}".encode()).hexdigest()
        try:
            conn.execute("""INSERT INTO caderno_erros (meta_id, criado_em, origem, fonte_nome, numero, chave, materia,
                            assunto, qid, real, origem_q, texto, enunciado, alternativas, correta, marcada, certeza,
                            comentario, coment_alts, fonte) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (int(meta_id), d.get("data") or hoje_local().isoformat(), origem, d.get("nome"), e.get("n"),
                          chave, e.get("m"), e.get("a"), e.get("id"), 1 if e.get("real") else 0, e.get("r"),
                          e.get("t"), e.get("e"), _js.dumps(alts, ensure_ascii=False), g,
                          e.get("marcada") if isinstance(e.get("marcada"), int) else None, e.get("cert"),
                          e.get("c"), _js.dumps(e.get("ca"), ensure_ascii=False) if e.get("ca") else None, e.get("f")))
            n += 1
        except Exception:
            pass   # já guardado (mesma chave)
    conn.commit()
    return n

_ROMANOS_ALT = _re.compile(r"^\W*(apenas|somente|só)?\W*(I{1,3}|IV|VI{0,3}|IX|X)\b(\W+(e|,|apenas|somente|só|estão|está|corretas?|incorretas?|verdadeiras?|falsas?|(I{1,3}|IV|VI{0,3}|IX|X))\b)*\W*$", _re.I)
_VF_ALT = _re.compile(r"^\W*[VFCE](\W+[VFCE])+\W*$", _re.I)

def _pode_embaralhar(alts, enunciado=""):
    """Embaralha a múltipla escolha comum de 5 alternativas. NÃO embaralha (fica como no original):
    - julgamento de assertivas/sentenças (I, II, III, IV... e alternativas do tipo "I e III, apenas");
    - sequências de verdadeiro/falso ("V – F – V – F") e certo/errado;
    - alternativas que citam outras ("A e B", "todas as anteriores")."""
    if len(alts) != 5:
        return False
    txt = [_re.sub("<[^>]+>", " ", str(a)).strip() for a in alts]
    if any(_REF_ALTERNATIVA.search(a) for a in txt):
        return False
    if sum(1 for a in txt if _ROMANOS_ALT.match(a)) >= 3:
        return False
    if sum(1 for a in txt if _VF_ALT.match(a)) >= 3:
        return False
    enun = _re.sub("<[^>]+>", " ", str(enunciado or ""))
    if _re.search(r"(^|\s)(I|II|III|IV)\s*[.)–-]\s", enun) and _re.search(r"(^|\s)II\s*[.)–-]\s", enun):
        return False   # enunciado com assertivas numeradas
    return True

def erros_pendentes(conn, meta_id, materia=None, recentes_dias=None):
    _criar_tabelas_erros(conn)
    sql = "SELECT * FROM caderno_erros WHERE meta_id = ? AND status = 'ativa'"
    par = [int(meta_id)]
    if materia:
        sql += " AND materia = ?"; par.append(materia)
    df = pd.read_sql_query(sql, conn, params=par)
    if df.empty:
        return df
    hoje_txt = hoje_local().isoformat()
    df["_hoje"] = df["ultimo_acerto"].fillna("") == hoje_txt          # acertou hoje: volta outro dia
    df["_cert"] = df["certeza"].fillna("") == "certeza"
    if recentes_dias:
        corte = (hoje_local() - datetime.timedelta(days=int(recentes_dias))).isoformat()
        df["_rec"] = df["criado_em"].fillna("") >= corte
    else:
        df["_rec"] = False
    df = df[~df["_hoje"]]
    return df.sort_values(["_rec", "_cert", "tentativas", "criado_em"], ascending=[False, False, True, True])

def quiz_caderno_erros(conn, meta_id, chave, materia=None, recentes_dias=None, limite=10):
    """Quiz dentro do app só com as questões erradas (alternativas embaralhadas a cada rodada)."""
    import json as _js, random as _rnd
    df = erros_pendentes(conn, meta_id, materia, recentes_dias)
    total_ativas = conn.execute("SELECT COUNT(*) FROM caderno_erros WHERE meta_id = ? AND status = 'ativa'"
                                + (" AND materia = ?" if materia else ""),
                                (int(meta_id), materia) if materia else (int(meta_id),)).fetchone()[0]
    aprendidas = conn.execute("SELECT COUNT(*) FROM caderno_erros WHERE meta_id = ? AND status = 'aprendida'"
                              + (" AND materia = ?" if materia else ""),
                              (int(meta_id), materia) if materia else (int(meta_id),)).fetchone()[0]
    if not total_ativas and not aprendidas:
        return   # vazio: nada a mostrar (28/12/2026)
    st.markdown(f"**📕 Caderno de erros{(' – ' + materia) if materia else ''}** · {len(df)} para refazer agora"
                f" · {total_ativas} no caderno · {aprendidas} já aprendida(s)")
    st.caption(f"Só as questões que você errou nos cadernos e simulados. Cada uma sai do caderno depois de "
               f"{ERROS_ACERTOS_PARA_SAIR} acertos em dias diferentes; se errar, recomeça. As alternativas são "
               "embaralhadas a cada vez. Refazer aqui não entra no seu % de acerto geral.")
    rk = f"cerr_{chave}"
    sess = st.session_state.get(rk)
    if df.empty and not sess:
        if total_ativas:
            st.caption("As que faltam você já acertou hoje: elas voltam num outro dia.")
        return
    if not sess:
        if st.button(f"▶️ Refazer {min(limite, len(df))} questão(ões) erradas", key=f"{rk}_ini", type="primary"):
            ids = [int(x) for x in df["id"].head(limite)]
            st.session_state[rk] = {"ids": ids, "i": 0, "perm": {}, "resp": {}, "ok": 0}
            st.rerun()
        return
    ids, i = sess["ids"], sess["i"]
    if i >= len(ids):
        st.success(f"Rodada concluída: {sess['ok']} de {len(ids)} certas.")
        if st.button("Fechar o caderno de erros", key=f"{rk}_fim"):
            st.session_state.pop(rk, None)
            st.rerun()
        return
    eid = ids[i]
    r = conn.execute("SELECT * FROM caderno_erros WHERE id = ?", (eid,)).fetchone()
    cols = [c[0] for c in conn.execute("SELECT * FROM caderno_erros LIMIT 0").description]
    q = dict(zip(cols, r)) if r else None
    if not q:
        sess["i"] += 1; st.rerun()
    alts = _js.loads(q["alternativas"])
    if str(eid) not in sess["perm"]:
        ordem = list(range(len(alts)))
        if _pode_embaralhar(alts, q.get("enunciado")):
            _rnd.shuffle(ordem)
        sess["perm"][str(eid)] = ordem
    ordem = sess["perm"][str(eid)]
    L = "ABCDE"
    with st.container(border=True):
        st.caption(f"Questão {i + 1} de {len(ids)} · {q['materia']} – {q['assunto']} · veio de: {q['fonte_nome']}"
                   + (f" · {q['origem_q']}" if q.get("origem_q") else ""))
        if q.get("texto"):
            with st.expander("Texto de apoio"):
                st.markdown(q["texto"], unsafe_allow_html=True)
        st.markdown(q["enunciado"], unsafe_allow_html=True)
        rotulos = [f"{L[k]}) {_re.sub('<[^>]+>', '', str(alts[o]))}" for k, o in enumerate(ordem)]
        ja = sess["resp"].get(str(eid))
        if ja is None:
            esc = st.radio("Sua resposta", rotulos, index=None, key=f"{rk}_r_{eid}", label_visibility="collapsed")
            cert = st.radio("Certeza", ["✅ Certeza", "🤔 Dúvida", "🎲 Chute"], index=None, horizontal=True,
                            key=f"{rk}_c_{eid}")
            if st.button("✔ Confirmar resposta", key=f"{rk}_ok_{eid}", disabled=esc is None):
                k = rotulos.index(esc)
                acertou = ordem[k] == int(q["correta"])
                hoje_txt = hoje_local().isoformat()
                c_txt = {"✅ Certeza": "certeza", "🤔 Dúvida": "duvida", "🎲 Chute": "chute"}.get(cert)
                conn.execute("INSERT INTO caderno_erros_tent (erro_id, data, acertou, certeza) VALUES (?,?,?,?)",
                             (eid, hoje_txt, 1 if acertou else 0, c_txt))
                if acertou:
                    novo = int(q["acertos_seguidos"] or 0) + (0 if q.get("ultimo_acerto") == hoje_txt else 1)
                    conn.execute("UPDATE caderno_erros SET acertos_seguidos = ?, ultimo_acerto = ?, tentativas = tentativas + 1,"
                                 " status = ? WHERE id = ?",
                                 (novo, hoje_txt, "aprendida" if novo >= ERROS_ACERTOS_PARA_SAIR else "ativa", eid))
                    sess["ok"] += 1
                else:
                    conn.execute("UPDATE caderno_erros SET acertos_seguidos = 0, tentativas = tentativas + 1 WHERE id = ?",
                                 (eid,))
                conn.commit()
                sess["resp"][str(eid)] = k
                st.rerun()
        else:
            k = ja
            nova_g = ordem.index(int(q["correta"]))
            acertou = k == nova_g
            for kk, o in enumerate(ordem):
                txt = rotulos[kk]
                if kk == nova_g:
                    st.markdown(f"✅ **{txt}**")
                elif kk == k:
                    st.markdown(f"❌ ~~{txt}~~")
                else:
                    st.markdown(f"<span style='color:gray'>{txt}</span>", unsafe_allow_html=True)
            (st.success if acertou else st.error)(
                ("✅ Certo!" if acertou else f"❌ Errado. A certa é a {L[nova_g]}.")
                + (f" Na primeira vez você tinha marcado: “{_re.sub('<[^>]+>', '', str(alts[int(q['marcada'])]))[:160]}”."
                   if q.get("marcada") is not None and str(q.get("marcada")).isdigit() and int(q["marcada"]) < len(alts) else ""))
            if q.get("comentario"):
                st.markdown("**Por que a certa é a certa:** " + q["comentario"], unsafe_allow_html=True)
            if q.get("coment_alts"):
                try:
                    ca = _js.loads(q["coment_alts"])
                    linhas = [f"- **{L[kk]})** {ca[o]}" for kk, o in enumerate(ordem) if o < len(ca) and ca[o] and o != int(q["correta"])]
                    if linhas:
                        st.markdown("**Por que cada alternativa errada está errada:**\n" + "\n".join(linhas), unsafe_allow_html=True)
                except Exception:
                    pass
            if q.get("fonte"):
                st.caption("Fonte: " + _re.sub('<[^>]+>', '', str(q["fonte"])))
            ref = conn.execute("SELECT acertos_seguidos, status FROM caderno_erros WHERE id = ?", (eid,)).fetchone()
            if ref and ref[1] == "aprendida":
                st.caption("🎉 Essa saiu do caderno de erros: acertou em dois dias diferentes.")
            elif acertou:
                st.caption(f"Mais {ERROS_ACERTOS_PARA_SAIR - int(ref[0] or 0)} acerto(s) em outro dia e ela sai do caderno.")
            if st.button("Próxima ▶" if i + 1 < len(ids) else "Ver resumo", key=f"{rk}_prox_{eid}"):
                sess["i"] += 1
                st.rerun()


def historico_cadernos(conn, topico_ids, chave):
    """NOVO (01/12/2026): lista dos cadernos lançados (com opção de apagar, levando o tempo junto)."""
    import json as _js
    if not topico_ids:
        return
    marca = ",".join("?" * len(topico_ids))
    df_c = pd.read_sql_query(f"""SELECT e.id, e.lote, e.data, e.bateria, e.acertos, e.erros, e.detalhes FROM exercicios e
                                 WHERE e.detalhes IS NOT NULL AND e.topico_id IN ({marca}) ORDER BY e.id DESC""",
                             conn, params=[int(x) for x in topico_ids])
    if df_c.empty:
        if len(topico_ids) > 1:
            st.markdown("#### 📚 Cadernos lançados nesta matéria")
            st.caption("Nenhum caderno lançado ainda.")
        return
    st.markdown("#### 📚 Cadernos lançados" + (" neste bloco" if len(topico_ids) == 1 else " nesta matéria"))
    for _, r in df_c.iterrows():
        tot = int(r["acertos"]) + int(r["erros"])
        with st.container(border=True):
            st.markdown(f"**{r['data'][8:10]}/{r['data'][5:7]} · {r['bateria']}** · {r['acertos']}/{tot} "
                        f"(**{round(100 * int(r['acertos']) / max(1, tot))}%**)")
            try:
                d = _js.loads(r["detalhes"])
                partes = [f"{i['a']}: {i['ac']}/{i['resp']}" for i in d.get("itens", [])]
                cert = d.get("certeza") or [0, 0]
                st.caption(" · ".join(partes) + (f" · ✅ certeza {cert[0]}/{cert[1]}" if cert[1] else "")
                           + (f" · ❌ erradas: {d['erradas']}" if d.get("erradas") else ""))
            except Exception:
                pass
            if st.checkbox("Apagar este lançamento", key=f"cadhist_ck_{chave}_{r['id']}") and \
               st.button("🗑️ Confirmar", key=f"cadhist_del_{chave}_{r['id']}"):
                try:
                    conn.execute("DELETE FROM sessoes WHERE ref = ?", (f"lote:{r['lote']}",))
                    conn.execute("DELETE FROM exercicios WHERE id = ?", (int(r["id"]),))
                    conn.commit()
                    avisar("Lançamento do caderno apagado (o tempo dele saiu junto).")
                except Exception as ex:
                    avisar(f"NÃO foi apagado. Erro: {ex}", "error")
                st.rerun()

# -----------------------------------------------------------------------------
# NOVO: AVISOS DE CONFIRMAÇÃO (não somem quando a tela recarrega)
# -----------------------------------------------------------------------------
def avisar(msg, tipo="success"):
    """Guarda um aviso para mostrar depois do recarregamento da tela.
    Se foi uma gravação bem-sucedida, envia também a cópia para a nuvem e confirma."""
    if tipo in ("success", "info") and nuvem_estado()["ativa"]:
        ok, det = nuvem_enviar()
        msg += " ☁️ Cópia guardada na nuvem." if ok else ""
        if not ok:
            st.session_state.setdefault("_avisos", []).append(
                ("error", f"Salvo no app, mas NÃO na nuvem ({det}). Se o app reiniciar, isto pode se perder. "
                          "Tente salvar de novo e, se repetir, me avise."))
    st.session_state.setdefault("_avisos", []).append((tipo, msg))

def mostrar_avisos():
    for tipo, msg in st.session_state.pop("_avisos", []):
        icone = {"success": "✅", "error": "❌", "warning": "⚠️", "info": "ℹ️"}.get(tipo, "ℹ️")
        getattr(st, tipo)(f"{icone} {msg}")
        try:
            st.toast(msg[:140], icon=icone)
        except Exception:
            pass

def conferir_status(conn, topico_id):
    """Relê do banco o status e os minutos do bloco, para confirmar a gravação."""
    r = conn.execute("SELECT nome, status, COALESCE(minutos_estudados, 0) FROM topicos WHERE id = ?", (int(topico_id),)).fetchone()
    return r

# -----------------------------------------------------------------------------
# NOVO (24/11/2026): avanço no edital calculado em um só lugar
# (usado na aba 📖 Avanço no edital, na barra da tela Hoje e no aviso ao concluir um bloco)
# -----------------------------------------------------------------------------
def _pct1(x):
    """Percentual com uma casa decimal e vírgula (padrão brasileiro)."""
    return f"{x:.1%}".replace(".", ",")

def avanco_edital_meta(conn, meta_id):
    """Retorna (linhas, resumo, avanço global ponderado, previsto até hoje) da meta do CFO."""
    hoje = hoje_local()
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    idx_hoje = (hoje - inicio).days
    blocos = [{"materia": m, "nome": n, "status": stt,
               "idx": ((sem - 1) * 7 + dia) if sem is not None and dia is not None else None}
              for m, n, stt, sem, dia in conn.execute(
                  """SELECT m.nome, t.nome, t.status, t.semana, t.dia FROM topicos t
                     JOIN materias m ON t.materia_id = m.id WHERE m.meta_id = ?""", (int(meta_id),)).fetchall()]
    linhas = edital_cfo.calcular_avanco(blocos, idx_hoje)
    resumo = edital_cfo.resumo_por_materia(linhas)
    av_p, es_p = edital_cfo.avanco_global(resumo, ponderado=True)
    return linhas, resumo, av_p, es_p

def _meta_cfo_do_topico(conn, topico_id):
    """(meta_id, matéria, nome do bloco) se o bloco é do cronograma do CFO; senão None."""
    r = conn.execute("""SELECT mt.id, m.nome, t.nome FROM topicos t JOIN materias m ON t.materia_id = m.id
                        JOIN metas mt ON m.meta_id = mt.id WHERE t.id = ? AND mt.nome = ?""",
                     (int(topico_id), CRONO_META_NOME)).fetchone()
    return r

def aviso_avanco_edital(conn, topico_id, antes):
    """Compara o avanço antes e depois de mudar o status do bloco e avisa a diferença."""
    try:
        info = _meta_cfo_do_topico(conn, topico_id)
        if not info or antes is None:
            return
        mid, materia, nome = info
        if not edital_cfo.itens_do_bloco(materia, nome):
            return  # bloco de revisão, questões, lei seca etc.: não muda o avanço
        _, resumo_d, av_d, _ = avanco_edital_meta(conn, mid)
        resumo_a, av_a = antes
        m_a = resumo_a.get(materia, (0,))[0]
        m_d = resumo_d.get(materia, (0,))[0]
        if abs(av_d - av_a) < 1e-9 and abs(m_d - m_a) < 1e-9:
            return
        st.session_state.setdefault("_avisos", []).append(
            ("info", f"📖 Avanço no edital: {materia} {m_a:.0%} → {m_d:.0%} · Geral {_pct1(av_a)} → {_pct1(av_d)}"))
    except Exception:
        pass

def _foto_avanco(conn, topico_id):
    try:
        info = _meta_cfo_do_topico(conn, topico_id)
        if not info:
            return None
        _, resumo, av, _ = avanco_edital_meta(conn, info[0])
        return resumo, av
    except Exception:
        return None

def salvar_status_com_aviso(conn, topico_id, status, minutos=None):
    antes = _foto_avanco(conn, topico_id)
    try:
        salvar_status_topico(conn, topico_id, status, minutos)
        r = conferir_status(conn, topico_id)
        if r and r[1] == status:
            avisar(f"Salvo e conferido: \"{r[0].split(' · ', 1)[-1]}\" está como {r[1]}, com {r[2]} min registrados.")
            aviso_avanco_edital(conn, topico_id, antes)
        else:
            avisar("O app tentou salvar, mas ao conferir o banco o status não mudou. Tente de novo e, se repetir, me avise.", "error")
    except Exception as e:
        avisar(f"NÃO foi salvo. Erro: {e}", "error")

# -----------------------------------------------------------------------------
# NOVO: DIA DE ESCALA – desloca o cronograma inteiro 1 dia útil para frente
# -----------------------------------------------------------------------------
import json as _json_esc

def ler_escalas(meta_id):
    try:
        return _json_esc.loads(get_config(f"escalas_{meta_id}", "[]"))
    except Exception:
        return []

def gravar_escalas(meta_id, lista):
    set_config(f"escalas_{meta_id}", _json_esc.dumps(sorted(set(lista))))

def deslocar_cronograma(conn, meta_id, a_partir_idx, passo):
    """Move em 'passo' dias úteis todos os blocos cujo índice (semana-1)*7+dia seja >= a_partir_idx.
    Sábado e domingo não contam: o bloco de sexta vai para a segunda seguinte."""
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    linhas = conn.execute("""SELECT t.id, t.nome, t.semana, t.dia FROM topicos t JOIN materias m ON t.materia_id = m.id
                             WHERE m.meta_id = ? AND t.semana IS NOT NULL""", (int(meta_id),)).fetchall()
    movidos = 0
    for tid, nome, sem, dia in linhas:
        idx = (int(sem) - 1) * 7 + int(dia)
        if idx >= a_partir_idx:
            novo = _somar_dias_uteis(idx, passo)
            nsem, ndia = novo // 7 + 1, novo % 7
            conn.execute("UPDATE topicos SET semana = ?, dia = ?, nome = ? WHERE id = ?",
                         (nsem, ndia, nome_topico_crono(nsem, ndia, topico_sem_prefixo(nome), inicio), tid))
            movidos += 1
    conn.commit()
    return movidos

def ultima_data_cronograma(conn, meta_id):
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    r = conn.execute("""SELECT MAX((t.semana - 1) * 7 + t.dia) FROM topicos t JOIN materias m ON t.materia_id = m.id
                        WHERE m.meta_id = ? AND t.semana IS NOT NULL""", (int(meta_id),)).fetchone()[0]
    return None if r is None else inicio + datetime.timedelta(days=int(r))

# -----------------------------------------------------------------------------
# NOVO: FIQUEI PARA TRÁS – recomeçar o cronograma a partir de hoje
# O que já foi concluído fica onde está. Tudo o que está pendente (inclusive o que
# ficou para trás) é reorganizado, em ordem, a partir de hoje, SEM passar da data final.
# Para caber: (1) sobras de dias atrasados são juntadas num mesmo dia quando cabem em 4 h;
# (2) se ainda faltar espaço, saem os dias de REVISÃO GERAL mais antigos da reta final
# (nunca conteúdo novo, nunca simulado, nunca a última semana).
# -----------------------------------------------------------------------------
MINUTOS_DIA = 240

def _idx_de_data(inicio, data):
    """Índice do dia no cronograma: (semana-1)*7 + dia = dias corridos desde o início (segunda da semana 1).
    NOVO (01/11/2026): conta todos os dias do calendário, inclusive sábado e domingo (escala 24×72)."""
    return (data - inicio).days

def _somar_dias_uteis(idx, passo):
    """Anda 'passo' dias úteis (seg a sex) a partir do índice idx (usado pelo 'dia de escala' antigo)."""
    d = idx
    while passo != 0:
        d += 1 if passo > 0 else -1
        if d % 7 < 5:
            passo += -1 if passo > 0 else 1
    return d

def _bloco_de_revisao(materia, topico):
    t = topico.lower()
    # NOVO (01/12/2026): a "2ª passada" e os blocos só de questões AOCP também são revisão
    return (materia == REV or t.startswith("revisão") or "revisão geral" in t or "(semana de carnaval)" in t
            or t.startswith("2ª passada") or t.startswith("questões aocp") or t.startswith("revisão e questões"))

def planejar_recomeco(conn, meta_id, data_inicio):
    """Calcula o recomeço sem gravar nada. Devolve um dicionário com o plano ou com 'erro'."""
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    hoje_idx = _idx_de_data(inicio, data_inicio)
    linhas = conn.execute("""SELECT t.id, t.semana, t.dia, t.ordem, m.nome, t.nome, t.status,
                                    COALESCE(t.minutos_planejados, 0), COALESCE(t.minutos_estudados, 0)
                             FROM topicos t JOIN materias m ON t.materia_id = m.id
                             WHERE m.meta_id = ? AND t.semana IS NOT NULL""", (int(meta_id),)).fetchall()
    concluidos = {topico_sem_prefixo(r[5]) for r in linhas if r[6] == "Concluído"}
    vagas = sorted({(r[1] - 1) * 7 + r[2] for r in linhas if (r[1] - 1) * 7 + r[2] >= hoje_idx})
    dias = {}
    for r in linhas:
        if r[6] == "Concluído":
            continue
        tid, sem, dia, ordem, materia, nome, status, prev, feito = r
        topico = topico_sem_prefixo(nome)
        dias.setdefault((sem - 1) * 7 + dia, []).append({
            "id": tid, "ordem": ordem, "materia": materia, "topico": topico,
            "resta": max(prev - feito, 0) if status == "Parcial" else prev,
            # bloco dispensável num dia atrasado: caderno de erros/revisão curtos, ou lei seca já feita em outro bloco
            "dispensavel": (materia == REV and prev <= 30) or (topico.startswith("Lei seca:") and topico in concluidos)})
    unidades = []  # cada unidade = lista de blocos que vão para um mesmo dia
    for idx in sorted(dias):
        blocos = sorted(dias[idx], key=lambda b: b["ordem"])
        unidades.append({"idx": idx, "blocos": blocos, "atrasado": idx < hoje_idx})
    # (1) junta sobras de dias atrasados vizinhos quando cabem num dia
    descartados, juntadas = [], 0
    i = 0
    while i < len(unidades) - 1:
        a, b = unidades[i], unidades[i + 1]
        if a["atrasado"] and b["atrasado"]:
            total = sum(x["resta"] for x in a["blocos"] + b["blocos"])
            essenciais = [x for x in a["blocos"] + b["blocos"] if not x["dispensavel"]]
            if total <= MINUTOS_DIA:
                a["blocos"] += b["blocos"]
            elif sum(x["resta"] for x in essenciais) <= MINUTOS_DIA:
                descartados += [x for x in a["blocos"] + b["blocos"] if x["dispensavel"]]
                a["blocos"] = essenciais
            else:
                i += 1
                continue
            del unidades[i + 1]
            juntadas += 1
        else:
            i += 1
    # (2) corta revisões gerais mais antigas da reta final, se ainda faltar espaço
    excesso = len(unidades) - len(vagas)
    ultima_semana = set(vagas[-5:])
    cortados_dias = []
    if excesso > 0:
        for u in list(unidades):
            if excesso == 0:
                break
            so_revisao = all(_bloco_de_revisao(x["materia"], x["topico"]) and x["materia"] != SIM for x in u["blocos"])
            if not u["atrasado"] and so_revisao and u["idx"] not in ultima_semana:
                unidades.remove(u)
                cortados_dias.append(u)
                excesso -= 1
    if excesso > 0:
        return {"erro": f"Mesmo cortando revisões, faltam {excesso} dia(s) até o fim do cronograma."}
    mover = []
    for u, vaga in zip(unidades, vagas):
        for ordem, x in enumerate(u["blocos"], start=1):
            mover.append((x["id"], vaga // 7 + 1, vaga % 7, ordem, x["topico"]))
    return {"inicio": inicio, "mover": mover, "descartados": descartados, "cortados_dias": cortados_dias,
            "juntadas": juntadas, "vagas": len(vagas),
            "atrasados": sum(1 for u in unidades if u["atrasado"]) + juntadas}

def aplicar_recomeco(conn, meta_id, data_inicio):
    plano = planejar_recomeco(conn, meta_id, data_inicio)
    if "erro" in plano:
        return plano
    inicio = plano["inicio"]
    for tid, sem, dia, ordem, topico in plano["mover"]:
        conn.execute("UPDATE topicos SET semana = ?, dia = ?, ordem = ?, nome = ? WHERE id = ?",
                     (sem, dia, ordem, nome_topico_crono(sem, dia, topico, inicio), tid))
    apagar = [x["id"] for x in plano["descartados"]] + [x["id"] for u in plano["cortados_dias"] for x in u["blocos"]]
    for tid in apagar:  # só blocos pendentes, sem questões nem minutos registrados
        tem_registro = conn.execute("SELECT 1 FROM exercicios WHERE topico_id = ? UNION SELECT 1 FROM sessoes WHERE topico_id = ?",
                                    (tid, tid)).fetchone()
        if not tem_registro:
            conn.execute("DELETE FROM topicos WHERE id = ? AND status = 'Pendente' AND COALESCE(minutos_estudados, 0) = 0", (tid,))
    conn.commit()
    resumo = []
    for u in plano["cortados_dias"]:
        d = inicio + datetime.timedelta(days=int(u["idx"]))
        resumo.append(f"{d:%d/%m}: " + " + ".join(f'{x["materia"]} ({x["topico"]})' for x in u["blocos"]))
    plano["resumo_cortes"] = resumo
    return plano

# -----------------------------------------------------------------------------
# NOVO (01/11/2026): MINHA ESCALA (24×72 ou 24×48)
# Cada dia do calendário ganha um tipo, conforme a escala de serviço:
#   🚓 serviço · 😴 pós-serviço · 📚 livre (+ dias especiais marcados à mão).
# Cada tipo tem a sua meta de minutos. O cronograma é distribuído pelos dias de
# verdade (inclusive sábado e domingo), em ordem, sem passar da data final.
# Com a reorganização automática ligada, o que ficou pendente de dias anteriores é
# redistribuído sozinho, uma vez por dia, ao abrir o app (sem precisar de botão).
# -----------------------------------------------------------------------------
TIPOS_DIA = {"servico": "🚓 Dia de serviço", "pos": "😴 Pós-serviço", "livre": "📚 Dia livre", "folga": "🛌 Sem estudo"}
ESCALAS = {"24×72": 4, "24×48": 3}
ESCALA_PADRAO = {"ativa": False, "ref_servico": None, "ciclo": 4, "auto": True, "desde": None, "fim": None,
                 "min": {"servico": 0, "pos": 90, "livre": 270}, "especiais": {}}

def ler_escala(meta_id):
    cfg = {**ESCALA_PADRAO, "min": dict(ESCALA_PADRAO["min"]), "especiais": {}}
    try:
        salvo = _json_esc.loads(get_config(f"minha_escala_{meta_id}", "{}"))
        cfg.update({k: v for k, v in salvo.items() if k in cfg})
        cfg["min"] = {**ESCALA_PADRAO["min"], **salvo.get("min", {})}
    except Exception:
        pass
    if not cfg.get("ref_servico"):
        cfg["ativa"] = False
    return cfg

def gravar_escala(meta_id, cfg):
    set_config(f"minha_escala_{meta_id}", _json_esc.dumps(cfg, ensure_ascii=False))

def escala_ativa(meta_id):
    return bool(ler_escala(meta_id)["ativa"])

def tipo_do_dia(cfg, data):
    esp = cfg.get("especiais", {}).get(data.isoformat())
    if esp in TIPOS_DIA:
        return esp
    k = (data - datetime.date.fromisoformat(cfg["ref_servico"])).days % int(cfg.get("ciclo", 4))
    return "servico" if k == 0 else ("pos" if k == 1 else "livre")

def minutos_do_dia(cfg, data):
    t = tipo_do_dia(cfg, data)
    return 0 if t == "folga" else int(cfg["min"].get(t, 0))

def _bloco_leve(materia, topico):
    """Blocos curtos de fixação, bons para o pós-serviço: revisão, caderno de erros, lei seca, continuação."""
    return materia == REV or topico.startswith("Lei seca:") or topico.startswith("Continuação:")

def _corte_por_escala(item):
    """Ordem de corte quando não cabe tudo até a data final (menor = sai primeiro). None = nunca sai."""
    t, m = item["topico"], item["materia"]
    if m == SIM or item["feito"] > 0 or item["status"] != "Pendente":
        return None
    if t.startswith("Revisão geral"):
        return 1          # revisões gerais da reta final (as mais antigas primeiro)
    if m == REV and item["prev"] <= 30 and t.lower().startswith("caderno de erros"):
        return 2          # caderno de erros de 30 min (a revisão da semana continua)
    return None

def planejar_pela_escala(conn, meta_id, data_inicio, cfg=None, data_fim=None, fixos=()):
    """Calcula (sem gravar) a distribuição dos blocos pendentes pelos dias da escala, de data_inicio até a data final."""
    cfg = cfg or ler_escala(meta_id)
    if not cfg.get("ref_servico"):
        return {"erro": "Informe a data de um dia de serviço para o app calcular a sua escala."}
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    data_inicio = max(data_inicio, inicio)
    # a data final fica guardada na escala (senão ela "encolheria" a cada reorganização)
    fim = data_fim or (datetime.date.fromisoformat(cfg["fim"]) if cfg.get("fim") else ultima_data_cronograma(conn, meta_id))
    if fim is None or fim < data_inicio:
        return {"erro": "O cronograma já terminou: não há dias para reorganizar."}
    _fora = set(nao_couberam_ids(meta_id))   # NOVO (28/12/2026): os que ficaram de fora voltam à fila
    linhas = conn.execute("""SELECT t.id, t.semana, t.dia, t.ordem, m.nome, t.nome, t.status,
                                    COALESCE(t.minutos_planejados, 0), COALESCE(t.minutos_estudados, 0)
                             FROM topicos t JOIN materias m ON t.materia_id = m.id
                             WHERE m.meta_id = ? AND (t.semana IS NOT NULL OR t.id IN (%s))
                             ORDER BY t.semana, t.dia, t.ordem""" % (",".join(str(int(i)) for i in _fora) or "0"),
                          (int(meta_id),)).fetchall()
    fila, ocupado_hoje = [], 0
    hoje_idx = _idx_de_data(inicio, data_inicio)
    for tid, sem, dia, ordem, materia, nome, status, prev, feito in linhas:
        idx = (sem - 1) * 7 + dia if sem is not None and dia is not None else 10 ** 6
        if status == "Concluído":
            if idx == hoje_idx:
                ocupado_hoje += prev   # o que já foi concluído hoje ocupa o tempo de hoje
            continue
        if tid in fixos:
            continue   # bloco que fica onde está (ex.: os outros blocos de hoje, ao adiar um deles)
        resta = max(prev - feito, 15) if status == "Parcial" else prev
        fila.append({"id": tid, "materia": materia, "topico": topico_sem_prefixo(nome), "status": status,
                     "prev": prev, "feito": feito, "resta": resta, "idx": idx, "ordem": ordem})
    fila.sort(key=lambda x: (x["idx"], x["ordem"]))
    dias = []
    d = data_inicio
    while d <= fim:
        cap = minutos_do_dia(cfg, d) - (ocupado_hoje if d == data_inicio else 0)
        if cap > 0:
            dias.append((d, tipo_do_dia(cfg, d), cap))
        d += datetime.timedelta(days=1)
    capacidade = sum(c for _, _, c in dias)
    necessario = sum(x["resta"] for x in fila)
    # se não cabe, sai primeiro o que é dispensável (revisões gerais e cadernos de erros), sempre com folga de 5%
    cortes = []
    for nivel in (1, 2):
        if necessario <= capacidade * 0.95:
            break
        for x in [x for x in fila if _corte_por_escala(x) == nivel]:
            if necessario <= capacidade * 0.95:
                break
            fila.remove(x)
            cortes.append(x)
            necessario -= x["resta"]
    JANELA, TOLERANCIA = 10, 10
    plano, ultimo_simulado = [], None
    for d, tipo, cap in dias:
        if not fila:
            break
        usados, escolhidos = 0, []
        for so_leves in ((True, False) if tipo == "pos" else (False,)):
            bloqueadas = set()   # a ordem dentro de cada matéria nunca é invertida
            for x in fila[:JANELA]:
                if x in escolhidos:
                    continue
                livre_materia = x["materia"] == REV or x["materia"] not in bloqueadas
                cabe = usados + x["resta"] <= cap + TOLERANCIA
                serve = (not so_leves) or _bloco_leve(x["materia"], x["topico"])
                if x["materia"] == SIM and ultimo_simulado and (d - ultimo_simulado).days < 7:
                    serve = False   # simulados com pelo menos 1 semana entre eles
                if livre_materia and cabe and serve:
                    escolhidos.append(x)
                    usados += x["resta"]
                elif x["materia"] != REV:
                    bloqueadas.add(x["materia"])
        if not escolhidos and tipo == "livre" and fila and not (
                fila[0]["materia"] == SIM and ultimo_simulado and (d - ultimo_simulado).days < 7):
            escolhidos.append(fila[0])   # bloco maior que o dia livre (ex.: simulado) vai sozinho
        if any(x["materia"] == SIM for x in escolhidos):
            ultimo_simulado = d
        for ordem, x in enumerate(escolhidos, start=1):
            fila.remove(x)
            plano.append((x["id"], d, ordem, x["topico"]))
    por_tipo = {}
    for _, t, c in dias:
        por_tipo[t] = por_tipo.get(t, 0) + 1
    res = {"inicio": inicio, "plano": plano, "cortes": cortes, "capacidade": capacidade,
           "necessario": necessario, "fim": fim, "por_tipo": por_tipo, "sobra": fila, "dias": len(dias)}
    if fila:
        res["erro"] = (f"Não coube tudo até {fim:%d/%m/%Y}: faltam cerca de {sum(x['resta'] for x in fila) / 60:.0f} h "
                       f"({len(fila)} blocos). Aumente um pouco a meta dos dias livres ou do pós-serviço.")
    return res

def nao_couberam_ids(meta_id):
    try:
        return [int(x) for x in _json_esc.loads(get_config(f"nao_couberam_{meta_id}", "[]"))]
    except Exception:
        return []

def aplicar_pela_escala(conn, meta_id, data_inicio, cfg=None, parcial=False):
    """parcial=True (NOVO 28/12/2026): se não couber tudo até a prova, aplica o que cabe e guarda o resto
    na lista 📥 Não couberam (sem data). Eles voltam sozinhos quando sobrar espaço."""
    plano = planejar_pela_escala(conn, meta_id, data_inicio, cfg)
    if "erro" in plano and not (parcial and "plano" in plano):
        return plano
    inicio = plano["inicio"]
    sobra = plano.get("sobra") or []
    for x in sobra:
        conn.execute("UPDATE topicos SET semana = NULL, dia = NULL, nome = ? WHERE id = ?", (x["topico"], x["id"]))
    conn.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES (?, ?)",   # mesma conexão (evita "database is locked")
                 (f"nao_couberam_{meta_id}", _json_esc.dumps([x["id"] for x in sobra])))
    if sobra:
        plano["parcial"] = True
    for tid, d, ordem, topico in plano["plano"]:
        idx = (d - inicio).days
        sem, dia = idx // 7 + 1, idx % 7
        conn.execute("UPDATE topicos SET semana = ?, dia = ?, ordem = ?, nome = ? WHERE id = ?",
                     (sem, dia, ordem, nome_topico_crono(sem, dia, topico, inicio), tid))
    for x in plano["cortes"]:  # só blocos pendentes, sem questões nem minutos registrados
        tem_registro = conn.execute("SELECT 1 FROM exercicios WHERE topico_id = ? UNION SELECT 1 FROM sessoes WHERE topico_id = ?",
                                    (x["id"], x["id"])).fetchone()
        if not tem_registro:
            conn.execute("DELETE FROM topicos WHERE id = ? AND status = 'Pendente' AND COALESCE(minutos_estudados, 0) = 0", (x["id"],))
    conn.commit()
    return plano

# NOVO (17/11/2026): "Hoje não vou estudar este bloco" — adia para outro dia sem apagar nada
def _gravar_posicao(conn, tid, idx, ordem, topico, inicio, passo):
    sem, dia = idx // passo + 1, idx % passo
    conn.execute("UPDATE topicos SET semana = ?, dia = ?, ordem = ?, nome = ? WHERE id = ?",
                 (sem, dia, ordem, nome_topico_crono(sem, dia, topico, inicio), tid))

def adiar_bloco(conn, meta_id, topico_id):
    """Tira o bloco de hoje e o encaixa mais adiante. Com a escala ligada, redistribui os blocos de amanhã em
    diante (os outros blocos de hoje ficam onde estão); se não couber sem cortar nada, vai para o próximo dia de estudo.
    Devolve a nova data do bloco."""
    hoje = hoje_local()
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    cfg = ler_escala(meta_id)
    passo = 7 if cfg["ativa"] else 5
    linha = conn.execute("SELECT semana, dia, nome, materia_id, ordem FROM topicos WHERE id = ?", (int(topico_id),)).fetchone()
    if not linha:
        raise ValueError("bloco não encontrado")
    topico = topico_sem_prefixo(linha[2])
    idx_bloco = (linha[0] - 1) * passo + linha[1]
    # os blocos seguintes da MESMA matéria no mesmo dia (ex.: a lei seca daquele assunto) vão junto,
    # para a ordem da matéria nunca ser invertida
    juntos = [r[0] for r in conn.execute(
        f"""SELECT id FROM topicos WHERE materia_id = ? AND status != 'Concluído' AND semana IS NOT NULL
            AND (semana - 1) * {passo} + dia = ? AND ordem > ? ORDER BY ordem""",
        (linha[3], idx_bloco, linha[4] or 0))]
    mover = {int(topico_id), *juntos}
    _foto_cronograma(conn, meta_id)   # permite ↩️ Desfazer (vale só hoje)
    conn.execute("UPDATE topicos SET adiado_vezes = COALESCE(adiado_vezes, 0) + 1 WHERE id = ?", (int(topico_id),))
    amanha = hoje + datetime.timedelta(days=1)
    if cfg["ativa"]:
        hoje_idx = _idx_de_data(inicio, hoje)
        fixos = {tid for tid, sem, dia in conn.execute(
            """SELECT t.id, t.semana, t.dia FROM topicos t JOIN materias m ON t.materia_id = m.id
               WHERE m.meta_id = ? AND t.semana IS NOT NULL AND t.status != 'Concluído'""", (int(meta_id),))
            if (sem - 1) * 7 + dia <= hoje_idx and tid not in mover}
        try:
            plano = planejar_pela_escala(conn, meta_id, amanha, cfg, fixos=fixos)
        except Exception:
            plano = {"erro": "falhou"}
        if "erro" not in plano and not plano.get("cortes"):
            for tid, d, ordem, top in plano["plano"]:
                _gravar_posicao(conn, tid, (d - inicio).days, ordem, top, inicio, 7)
            conn.commit()
            return next(d for tid, d, _, _ in plano["plano"] if tid == int(topico_id))
        # não coube sem cortes: vai para o primeiro dia de estudo depois de hoje, como primeiro bloco do dia
        d = amanha
        while minutos_do_dia(cfg, d) <= 0 and (d - amanha).days < 14:
            d += datetime.timedelta(days=1)
        idx = (d - inicio).days
    else:
        idx_hoje = (hoje - inicio).days
        idx = (idx_hoje // 7) * 5 + min(idx_hoje % 7, 4) + 1   # próximo dia útil (seg a sex)
        d = inicio + datetime.timedelta(weeks=idx // 5, days=idx % 5)
    conn.execute(f"""UPDATE topicos SET ordem = ordem + ? WHERE id IN (SELECT t.id FROM topicos t
                     JOIN materias m ON t.materia_id = m.id WHERE m.meta_id = ? AND (t.semana - 1) * {passo} + t.dia = ?)""",
                 (len(mover), int(meta_id), idx))
    _gravar_posicao(conn, int(topico_id), idx, 1, topico, inicio, passo)
    for k, tid in enumerate(juntos, start=2):
        nome_j = conn.execute("SELECT nome FROM topicos WHERE id = ?", (tid,)).fetchone()[0]
        _gravar_posicao(conn, tid, idx, k, topico_sem_prefixo(nome_j), inicio, passo)
    conn.commit()
    return d

def resumo_cortes_escala(plano):
    if not plano.get("cortes"):
        return "nada"
    n_rev = sum(1 for x in plano["cortes"] if x["topico"].startswith("Revisão geral"))
    n_cad = len(plano["cortes"]) - n_rev
    partes = []
    if n_rev:
        partes.append(f"{n_rev} bloco(s) de revisão geral da reta final")
    if n_cad:
        partes.append(f"{n_cad} caderno(s) de erros de 30 min")
    return " e ".join(partes)

# NOVO (03/11/2026): proteções da reorganização automática
DATA_PROVA_CFO = datetime.date(2027, 2, 28)

def _foto_cronograma(conn, meta_id):
    """Guarda a posição de todos os blocos (e os blocos inteiros) para poder desfazer a reorganização do dia."""
    cols = [c[1] for c in conn.execute("PRAGMA table_info(topicos)").fetchall()]
    linhas = conn.execute(f"SELECT {', '.join('t.' + c for c in cols)} FROM topicos t JOIN materias m ON t.materia_id = m.id "
                          "WHERE m.meta_id = ?", (int(meta_id),)).fetchall()
    set_config(f"desfazer_auto_{meta_id}", _json_esc.dumps(
        {"data": hoje_local().isoformat(), "cols": cols, "linhas": [list(l) for l in linhas]}, ensure_ascii=False))

def desfazer_disponivel(meta_id):
    try:
        foto = _json_esc.loads(get_config(f"desfazer_auto_{meta_id}", "{}"))
        return foto if foto.get("data") == hoje_local().isoformat() else None
    except Exception:
        return None

def desfazer_reorganizacao(conn, meta_id):
    """Volta os blocos para as datas de antes da reorganização de hoje e devolve os blocos retirados.
    O que você estudou e marcou depois disso (status, minutos, questões) é mantido."""
    foto = desfazer_disponivel(meta_id)
    if not foto:
        return 0
    cols = foto["cols"]
    i = {c: k for k, c in enumerate(cols)}
    existentes = {r[0] for r in conn.execute("SELECT t.id FROM topicos t JOIN materias m ON t.materia_id = m.id "
                                             "WHERE m.meta_id = ?", (int(meta_id),))}
    n = 0
    for l in foto["linhas"]:
        if l[i["id"]] in existentes:
            conn.execute("UPDATE topicos SET semana = ?, dia = ?, ordem = ?, nome = ? WHERE id = ?",
                         (l[i["semana"]], l[i["dia"]], l[i["ordem"]], l[i["nome"]], l[i["id"]]))
        else:
            conn.execute(f"INSERT INTO topicos ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", l)
        n += 1
    conn.commit()
    set_config(f"desfazer_auto_{meta_id}", "{}")
    return n

def _eh_conteudo_novo(materia, topico):
    return materia not in (REV, SIM, RED) and not topico.startswith(
        ("Revisão", "Só lei seca", "Exatas mistas", "Questões AOCP e revisão"))

def dias_revisao_final(conn, meta_id):
    """(dias só de revisão/simulado depois do último conteúdo novo, data do último conteúdo novo, data final)."""
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    linhas = conn.execute("""SELECT t.semana, t.dia, m.nome, t.nome FROM topicos t JOIN materias m ON t.materia_id = m.id
                             WHERE m.meta_id = ? AND t.semana IS NOT NULL""", (int(meta_id),)).fetchall()
    if not linhas:
        return None
    passo = 7 if escala_ativa(meta_id) else 5
    def data(sem, dia):
        idx = (sem - 1) * passo + dia
        return inicio + (datetime.timedelta(days=idx) if passo == 7 else datetime.timedelta(weeks=idx // 5, days=idx % 5))
    conteudo = [data(s, d) for s, d, m, n in linhas if _eh_conteudo_novo(m, topico_sem_prefixo(n))]
    if not conteudo:
        return None
    ult = max(conteudo)
    fim = max(data(s, d) for s, d, _, _ in linhas)
    n = len({data(s, d) for s, d, _, _ in linhas if data(s, d) > ult})
    return n, ult, fim

def texto_revisao_final(conn, meta_id):
    r = dias_revisao_final(conn, meta_id)
    if not r:
        return "", "ok"
    n, ult, fim = r
    nivel = "ok" if n >= 8 else ("atencao" if n >= 5 else "critico")
    txt = (f"Revisão final: **{n} dia(s)** só de revisão e simulados (o conteúdo novo termina em {ult:%d/%m}; "
           f"o cronograma vai até {fim:%d/%m}).")
    if nivel == "atencao":
        txt += " ⚠️ Está ficando curta: evite perder mais dias e use as folgas para repor."
    elif nivel == "critico":
        txt += (" 🔴 Muito curta: o ritmo não está sustentável. Aumente a meta dos dias livres ou do pós-serviço "
                "em 🗓️ Cronograma → Minha escala, ou reponha nas folgas.")
    return txt, nivel

def reorganizar_automatico(conn, meta_id):
    """Uma vez por dia: se há blocos pendentes de dias anteriores, redistribui tudo pela escala a partir de hoje."""
    cfg = ler_escala(meta_id)
    est = nuvem_estado()
    if not cfg["ativa"] or not cfg.get("auto", True) or (est["ativa"] and est["status"] != "ok"):
        return
    hoje = hoje_local()
    chave = f"escala_auto_{meta_id}"
    marca = hoje.isoformat() + "p"   # "p" (28/12/2026): versão que reorganiza mesmo sem caber tudo; roda de novo hoje
    if get_config(chave, "") == marca:
        return
    set_config(chave, marca)
    atr = blocos_atrasados(conn, meta_id, hoje)
    if atr.empty:
        return
    try:
        _foto_cronograma(conn, meta_id)   # para o botão ↩️ Desfazer (vale só hoje)
        r = aplicar_pela_escala(conn, meta_id, hoje, cfg, parcial=True)
    except Exception as e:
        avisar(f"A reorganização automática não foi feita. Erro: {e}", "error")
        return
    if "erro" in r and "plano" not in r:
        avisar("🔁 " + r["erro"], "warning")
    elif r.get("parcial"):
        avisar(f"🔁 {len(atr)} bloco(s) pendentes foram redistribuídos a partir de hoje. "
               f"{len(r['sobra'])} bloco(s) (≈ {sum(x['resta'] for x in r['sobra']) / 60:.0f} h) não couberam até a prova "
               "e ficaram na lista 📥 Não couberam, no quadro do dia.", "warning")
    else:
        rev_txt, nivel = texto_revisao_final(conn, meta_id)
        avisar(f"🔁 {len(atr)} bloco(s) que ficaram pendentes foram redistribuídos sozinhos pela sua escala, "
               f"a partir de hoje, até {r['fim']:%d/%m}. Retirados para caber: {resumo_cortes_escala(r)}. "
               + rev_txt.replace("**", "") + " Se você estudou e esqueceu de marcar, use ↩️ Desfazer no topo do dia.",
               "info" if nivel == "ok" else "warning")

# -----------------------------------------------------------------------------
# NOVO (22/10/2026): títulos dos blocos mostram tudo o que cobrem + Língua Estrangeira = Espanhol
# -----------------------------------------------------------------------------
RENOMEAR_TOPICOS_2026_10_22 = [
 ("Física",
  "cinemática e MUV",
  "grandezas, vetores e cinemática (MU e MUV)"),
 ("Física",
  "dinâmica e Leis de Newton",
  "dinâmica (Leis de Newton), quantidade de movimento e equilíbrio"),
 ("Física",
  "trabalho, energia e potência",
  "trabalho, energia, potência e gravitação"),
 ("Física",
  "eletrodinâmica (Lei de Ohm)",
  "eletrostática, eletrodinâmica e magnetismo"),
 ("Química",
  "átomo e tabela periódica",
  "misturas, átomo e tabela periódica"),
 ("Química",
  "soluções e estequiometria",
  "gases, soluções, estequiometria e água"),
 ("Química",
  "produtos perigosos e oxirredução",
  "produtos perigosos, oxirredução e siderurgia"),
 ("Química",
  "termoquímica, equilíbrio, pH e tampão",
  "termoquímica, cinética, equilíbrio e pH"),
 ("Química",
  "radioatividade e orgânica básica",
  "radioatividade, orgânica e química aplicada"),
 ("Matemática",
  "razão, proporção, porcentagem",
  "conjuntos numéricos, razão, proporção e porcentagem"),
 ("Matemática",
  "funções",
  "funções (inclusive exponencial e logarítmica), equações e inequações"),
 ("Matemática",
  "trigonometria e geometria analítica",
  "trigonometria, geometria analítica e sistemas"),
 ("Biologia",
  "fisiologia humana",
  "evolução, classificação, embriologia e fisiologia humana"),
 ("Informática",
  "Windows 11, arquivos e backup",
  "Windows 11, hardware e backup"),
 ("Informática",
  "internet, nuvem, Word e Writer",
  "internet, nuvem e editores (Word/Writer e PowerPoint/Impress)"),
 ("Língua Estrangeira",
  "interpretação e tempos verbais",
  "Espanhol: interpretação de textos e determinantes"),
 ("Língua Estrangeira",
  "modais e condicionais",
  "Espanhol: substantivos, adjetivos e pronomes"),
 ("Língua Estrangeira",
  "orações relativas e voz passiva",
  "Espanhol: verbos, advérbios, preposições e conjunções"),
 ("Língua Estrangeira",
  "questões",
  "Espanhol: acentuação, heterossemânticos e questões")
]

def ajuste_titulos_2026_10_22(conn):
    chave = "ajuste_titulos_2026_10_22"
    est = nuvem_estado()
    if get_config(chave, "") or (est["ativa"] and est["status"] != "ok"):
        return
    n = 0
    for materia, antigo, novo in RENOMEAR_TOPICOS_2026_10_22:
        linhas = conn.execute("""SELECT t.id, t.nome FROM topicos t JOIN materias m ON t.materia_id = m.id
                                 WHERE m.nome = ?""", (materia,)).fetchall()
        for tid, nome in linhas:
            if topico_sem_prefixo(nome) == antigo:
                prefixo = nome[: len(nome) - len(antigo)] if nome.endswith(antigo) else ""
                conn.execute("UPDATE topicos SET nome = ? WHERE id = ?", (prefixo + novo, tid))
                n += 1
        conn.execute("DELETE FROM orientacoes WHERE materia = ? AND topico = ? AND origem = 'padrao'", (materia, antigo))
    conn.commit()
    set_config(chave, f"feito ({n} blocos)")
    if n:
        avisar(f"Cronograma atualizado: {n} blocos de exatas, Informática e Espanhol ganharam títulos mais completos.", "info")

def ajuste_titulos_2026_11_21(conn):
    """NOVO (21/11/2026): títulos ajustados ao edital do 2º Tenente (os arts. 1º a 4º da CF não são cobrados).
    Só troca o nome; o progresso do bloco é mantido."""
    chave = "ajuste_titulos_2026_11_21"
    est = nuvem_estado()
    if get_config(chave, "") or (est["ativa"] and est["status"] != "ok"):
        return
    n = 0
    for materia, antigo, novo in edital_cfo.RENOMEAR_2026_11_21:
        linhas = conn.execute("""SELECT t.id, t.nome FROM topicos t JOIN materias m ON t.materia_id = m.id
                                 WHERE m.nome = ?""", (materia,)).fetchall()
        for tid, nome in linhas:
            if antigo in nome:
                conn.execute("UPDATE topicos SET nome = ? WHERE id = ?", (nome.replace(antigo, novo), tid))
                n += 1
        conn.execute("DELETE FROM orientacoes WHERE materia = ? AND topico LIKE ? AND origem = 'padrao'",
                     (materia, f"%{antigo}"))
    conn.commit()
    set_config(chave, f"feito ({n} blocos)")
    if n:
        avisar(f"Cronograma ajustado ao edital: {n} bloco(s) de Constitucional mudaram de título "
               "(os princípios fundamentais, arts. 1º a 4º, não são cobrados para 2º Tenente).", "info")

def ajuste_quimica_2026_11_24(conn):
    """NOVO (24/11/2026): blocos de Química reorganizados.
    Petróleo e combustíveis vão para o bloco de fogo; a orgânica é dividida em dois blocos
    (o bloco "questões AOCP" de Química vira "orgânica II"). Só troca o nome; o progresso do bloco é mantido."""
    chave = "ajuste_quimica_2026_11_24"
    est = nuvem_estado()
    if get_config(chave, "") or (est["ativa"] and est["status"] != "ok"):
        return
    n = 0
    renomear = getattr(edital_cfo, "RENOMEAR_2026_11_24", [
        ("Química", "fogo e combustão", "fogo, combustão, petróleo e combustíveis"),
        ("Química", "radioatividade, orgânica e química aplicada", "orgânica I: carbono, cadeias, funções e nomenclatura"),
        ("Química", "questões AOCP", "orgânica II: isomeria, acidez, reações, polímeros e radioatividade")])
    for materia, antigo, novo in renomear:
        linhas = conn.execute("""SELECT t.id, t.nome FROM topicos t JOIN materias m ON t.materia_id = m.id
                                 WHERE m.nome = ?""", (materia,)).fetchall()
        for tid, nome in linhas:
            assunto = topico_sem_prefixo(nome)
            if assunto == antigo or assunto.startswith(antigo + " ("):
                prefixo = nome[: len(nome) - len(assunto)]
                conn.execute("UPDATE topicos SET nome = ? WHERE id = ?", (prefixo + novo + assunto[len(antigo):], tid))
                n += 1
        conn.execute("DELETE FROM orientacoes WHERE materia = ? AND topico = ? AND origem = 'padrao'", (materia, antigo))
    conn.commit()
    set_config(chave, f"feito ({n} blocos)")
    if n:
        avisar("Química reorganizada: petróleo e combustíveis entraram no bloco de fogo, e a orgânica foi dividida "
               "em dois blocos. O bloco de fogo já tem o link da apostila.", "info")

def recomeco_automatico_20_10(conn):
    """Pedido em 20/10/2026: recomeçar o cronograma CFO a partir de 20/10. Roda uma vez só."""
    chave = "recomeco_2026_10_20"
    est = nuvem_estado()
    if get_config(chave, "") or (est["ativa"] and est["status"] != "ok"):
        return  # sem ler a nuvem, não mexe (para não trabalhar sobre dados velhos)
    meta = conn.execute("SELECT id FROM metas WHERE nome = ?", (CRONO_META_NOME,)).fetchone()
    if not meta:
        return
    data = max(hoje_local(), datetime.date(2026, 10, 20))
    plano = aplicar_recomeco(conn, meta[0], data)
    if "erro" in plano:
        set_config(chave, "erro: " + plano["erro"])
        return
    set_config(chave, f"feito em {data:%d/%m/%Y}")
    avisar(f"🔁 Cronograma recomeçado a partir de {data:%d/%m}: o que estava pendente foi reorganizado até 26/02. "
           f"Dias de revisão geral retirados para caber: {'; '.join(plano['resumo_cortes']) or 'nenhum'}.", "info")


# -----------------------------------------------------------------------------
# NOVO: ANÁLISE DE DESEMPENHO E AJUSTE (prova de Oficial do CBMPE, Tabela 10.2 do edital)
# Cada questão vale 1 ponto. Eliminado quem: tirar < 30% em algum bloco, zerar alguma
# matéria ou tirar < 30% no total (item 10.1.4).
# -----------------------------------------------------------------------------
QUESTOES_PROVA_CFO = {
    "Língua Portuguesa": 5, "Língua Estrangeira": 5, "Informática": 5, "Estatística": 5,
    "Matemática": 5, "Física": 5, "Química": 5, "Biologia": 5,
    "Direito Constitucional": 8, "Direito Administrativo": 7, "Legislação dos Militares de PE": 10, "Direito Penal Militar": 5,
}
BLOCOS_PROVA_CFO = {
    "Bloco I": ["Língua Portuguesa", "Língua Estrangeira", "Informática", "Estatística"],
    "Bloco II": ["Matemática", "Física", "Química", "Biologia"],
    "Bloco III": ["Direito Constitucional", "Direito Administrativo", "Legislação dos Militares de PE", "Direito Penal Militar"],
}
# Regras de eliminação conferidas no edital oficial de cada concurso (além do CFO)
REGRAS_CONHECIDAS = {
    "PCPE 2027 – Agente de Polícia": {
        "min_total": 30.0, "min_bloco_pct": None, "zerar": False,
        "fonte": "Edital nº 1 – PCPE (Cebraspe), itens 7.1.1, 8.1 e 8.11",
        "regra_texto": "eliminado com nota menor que 30 pontos nas objetivas, somando P1 e P2 (item 8.11.4)",
        "estimado": "O edital diz só o total de cada prova (P1 = 20 e P2 = 40 questões), não quantas questões cada matéria tem. "
                    "A divisão por matéria é uma estimativa (igual dentro de cada prova).",
    },
}

def config_prova(conn, meta_id):
    """Pesos e regras da prova do objetivo: CFO (embutido) ou edital salvo no app. None se não houver."""
    r = conn.execute("SELECT nome FROM metas WHERE id = ?", (int(meta_id),)).fetchone()
    if not r:
        return None
    nome = r[0]
    if nome == CRONO_META_NOME:
        return {"nome": nome, "cfo": True, "questoes": QUESTOES_PROVA_CFO, "blocos": BLOCOS_PROVA_CFO,
                "min_total": 21.0, "min_bloco_pct": 0.30, "zerar": True,
                "fonte": "Tabela 10.2 do edital CBMPE 002/2026",
                "regra_texto": "eliminado com menos de 30% em algum bloco, zerando alguma matéria ou com menos de 30% no total (item 10.1.4)",
                "estimado": ""}
    import json as _js
    e = conn.execute("SELECT conteudo FROM editais WHERE nome = ?", (nome,)).fetchone()
    if not e:
        return None
    try:
        ed = _js.loads(e[0])
    except Exception:
        return None
    questoes, blocos = {}, {}
    for m in ed.get("materias", []):
        if m.get("tipo") == "redacao":
            continue
        pts = float(m.get("pontos") or 0)
        if pts <= 0:
            continue
        nm = normalizar_nome_materia(m["nome"])
        questoes[nm] = pts
        blocos.setdefault(m.get("bloco") or "Prova objetiva", []).append(nm)
    if not questoes:
        return None
    regras = REGRAS_CONHECIDAS.get(nome, {"min_total": None, "min_bloco_pct": None, "zerar": False,
                                          "fonte": "edital salvo no app", "regra_texto": "", "estimado": ""})
    return {"nome": nome, "cfo": False, "questoes": questoes, "blocos": blocos, **regras}

MIN_QUESTOES_CONFIAVEL = 20   # abaixo disso o app não manda aumentar nem reduzir
PESO_NEUTRO = 10              # suavização: cada matéria "começa" com 10 questões imaginárias a 50%

# -----------------------------------------------------------------------------
# NOVO (17/11/2026): REVISÃO DA SEMANA PELA IA (Gemini)
# O app junta os números da semana (ele calcula); a IA só comenta e sugere ajustes.
# -----------------------------------------------------------------------------
def dados_da_semana(conn, meta_id, df=None, hoje=None, dias=7):
    hoje = hoje or hoje_local()
    ini = hoje - datetime.timedelta(days=dias - 1)
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    i0, i1 = _idx_de_data(inicio, ini), _idx_de_data(inicio, hoje)
    cfg = ler_escala(meta_id)
    linhas = [f"Período analisado: {ini:%d/%m/%Y} a {hoje:%d/%m/%Y}."]

    # 1. blocos previstos para o período
    bl = conn.execute("""SELECT (t.semana-1)*7+t.dia AS idx, m.nome, t.nome, t.status, t.minutos_planejados,
                                COALESCE(t.minutos_estudados,0), COALESCE(t.adiado_vezes,0), COALESCE(t.estudado,'')
                         FROM topicos t JOIN materias m ON t.materia_id = m.id
                         WHERE m.meta_id = ? AND t.semana IS NOT NULL AND (t.semana-1)*7+t.dia BETWEEN ? AND ?
                         ORDER BY idx, t.ordem""", (int(meta_id), i0, i1)).fetchall()
    conc = sum(1 for b in bl if b[3] == "Concluído")
    parc = sum(1 for b in bl if b[3] == "Parcial")
    linhas.append(f"\nBLOCOS PREVISTOS NO PERÍODO: {len(bl)} (concluídos {conc}, parciais {parc}, pendentes {len(bl) - conc - parc}).")
    for idx, mat, nome, stt, prev, feito, adi, est in bl:
        d = inicio + datetime.timedelta(days=int(idx))
        extra = f"; adiado {adi}x" if adi else ""
        nota = " | anotações: " + " / ".join(l.strip() for l in est.splitlines() if l.strip())[:300] if est.strip() else ""
        linhas.append(f"- {d:%d/%m} {mat}: {topico_sem_prefixo(nome)[:70]} → {stt}, {feito}/{prev} min{extra}{nota}")

    # 2. tempo estudado por dia × meta da escala
    ses = dict(conn.execute("""SELECT s.data, SUM(s.minutos) FROM sessoes s JOIN topicos t ON s.topico_id = t.id
                               JOIN materias m ON t.materia_id = m.id
                               WHERE m.meta_id = ? AND s.data BETWEEN ? AND ? GROUP BY s.data""",
                            (int(meta_id), ini.isoformat(), hoje.isoformat())).fetchall())
    linhas.append("\nTEMPO ESTUDADO POR DIA (registrado no app) × META:")
    tot_e = tot_m = 0
    for k in range(dias):
        d = ini + datetime.timedelta(days=k)
        meta_d = minutos_do_dia(cfg, d) if cfg["ativa"] else (MINUTOS_DIA if d.weekday() < 5 else 0)
        tipo = TIPOS_DIA.get(tipo_do_dia(cfg, d), "") if cfg["ativa"] else ("dia útil" if d.weekday() < 5 else "fim de semana")
        feito = int(ses.get(d.isoformat(), 0) or 0)
        tot_e += feito; tot_m += meta_d
        linhas.append(f"- {DIAS_ABREV[d.weekday()]} {d:%d/%m} ({tipo}): meta {meta_d} min, estudado {feito} min")
    linhas.append(f"Total: {tot_e} min estudados de {tot_m} min de meta.")

    # 3. questões, simulados e redações do período
    ex = conn.execute("""SELECT m.nome, SUM(e.acertos), SUM(e.acertos + e.erros) FROM exercicios e
                         JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                         WHERE m.meta_id = ? AND e.data BETWEEN ? AND ? GROUP BY m.nome""",
                      (int(meta_id), ini.isoformat(), hoje.isoformat())).fetchall()
    linhas.append("\nQUESTÕES NO PERÍODO: " + ("; ".join(f"{m}: {a}/{n} ({round(100 * a / n)}%)" for m, a, n in ex if n)
                                              or "nenhuma registrada"))
    try:
        sims = conn.execute("""SELECT s.nome, s.data, SUM(i.acertos), SUM(i.respondidas) FROM simulados s
                               JOIN simulado_itens i ON i.simulado_id = s.id WHERE s.meta_id = ? AND s.data BETWEEN ? AND ?
                               GROUP BY s.id""", (int(meta_id), ini.isoformat(), hoje.isoformat())).fetchall()
        if sims:
            linhas.append("SIMULADOS: " + "; ".join(f"{n} ({dt[8:10]}/{dt[5:7]}): {a}/{r}" for n, dt, a, r in sims))
        red = conn.execute("SELECT data, total FROM redacoes WHERE data BETWEEN ? AND ?",
                           (ini.isoformat(), hoje.isoformat())).fetchall()
        if red:
            linhas.append("REDAÇÕES CORRIGIDAS: " + "; ".join(f"{dt[8:10]}/{dt[5:7]}: nota {t}" for dt, t in red))
    except Exception:
        pass

    # 4. situação geral
    atr = blocos_atrasados(conn, meta_id, hoje)
    linhas.append(f"\nBLOCOS ATRASADOS HOJE (antes de hoje e não concluídos): {len(atr)}")
    adi = conn.execute("""SELECT m.nome, SUM(t.adiado_vezes) FROM topicos t JOIN materias m ON t.materia_id = m.id
                          WHERE m.meta_id = ? AND COALESCE(t.adiado_vezes,0) > 0 GROUP BY m.nome ORDER BY 2 DESC""",
                       (int(meta_id),)).fetchall()
    if adi:
        linhas.append("ADIAMENTOS ACUMULADOS POR MATÉRIA: " + "; ".join(f"{m} {n}x" for m, n in adi))
    if df is not None and not df.empty:
        linhas.append("DESEMPENHO GERAL POR MATÉRIA (calculado pelo app; peso = questões na prova): " + "; ".join(
            f"{r['materia']}: {int(r['feitas'])} questões" + (f", {r['pct']:.0%}" if r['feitas'] else "") +
            f", peso {int(r['questoes_prova'])}" for _, r in df.iterrows()))

    # 5. próximos 7 dias
    prox = conn.execute("""SELECT (t.semana-1)*7+t.dia AS idx, m.nome, t.nome, t.minutos_planejados
                           FROM topicos t JOIN materias m ON t.materia_id = m.id
                           WHERE m.meta_id = ? AND t.semana IS NOT NULL AND t.status != 'Concluído'
                             AND (t.semana-1)*7+t.dia BETWEEN ? AND ? ORDER BY idx, t.ordem""",
                        (int(meta_id), i1 + 1, i1 + 7)).fetchall()
    linhas.append("\nPRÓXIMOS 7 DIAS NO CRONOGRAMA:")
    for idx, mat, nome, prev in prox:
        d = inicio + datetime.timedelta(days=int(idx))
        linhas.append(f"- {DIAS_ABREV[d.weekday()]} {d:%d/%m}: {mat}: {topico_sem_prefixo(nome)[:60]} ({prev} min)")
    return ini, hoje, "\n".join(linhas)

def prompt_revisao_semana(dados, nome_meta):
    return f"""Você é um coach de estudos para concursos, experiente com a banca Instituto AOCP.
O aluno estuda para: {nome_meta}. Ele é policial militar em escala 24×72 (dia de serviço, pós-serviço e dias livres),
por isso a meta de cada dia muda. Os números abaixo foram CALCULADOS PELO APP: não refaça contas nem invente dados.

{dados}

Responda em português do Brasil, em no máximo 300 palavras, com estes títulos em negrito:
**📊 Como foi a semana** (2 a 3 frases, com os números principais)
**⚠️ Padrões que chamam atenção** (até 3 itens: ex.: matéria adiada repetidamente, dias abaixo da meta, matéria com acerto baixo, bloco parcial que se arrasta)
**🎯 3 ajustes para os próximos 7 dias** (concretos, citando dias e blocos da lista "PRÓXIMOS 7 DIAS"; não mude a ordem das matérias nem crie conteúdo novo)
**💬 Em uma frase** (avaliação franca, sem elogio vazio)

Regras: se faltar dado (ex.: nenhuma questão registrada), diga isso e sugira registrar, sem supor resultados.
Se uma anotação citar livro, capítulo, página ou aula sem dizer os assuntos, não suponha o conteúdo: trate como
"assunto não informado" e sugira escrever os títulos do sumário.
Não dê conselhos de conteúdo jurídico específico (artigos, prazos): o foco é rotina, ritmo e prioridades."""

def secao_revisao_semana(conn, meta_id, df=None):
    st.subheader("🤖 Revisão da semana (IA)")
    st.caption("O app junta os dados dos últimos 7 dias (blocos, minutos × meta da escala, adiamentos, questões, simulados, "
               "redações e o que você anotou em 📝 O que estudei) e a IA comenta e sugere 3 ajustes. "
               "Nada no cronograma é alterado: quem decide é você.")
    chave, modelo = _gemini_cfg()
    nome_meta = (conn.execute("SELECT nome FROM metas WHERE id = ?", (int(meta_id),)).fetchone() or ["seu objetivo"])[0]
    ultima = conn.execute("SELECT data, periodo, texto FROM revisoes_ia WHERE meta_id = ? ORDER BY id DESC LIMIT 1",
                          (int(meta_id),)).fetchone()
    if ultima and ultima[0] == hoje_local().isoformat():
        st.caption("Você já gerou a revisão hoje. Gerar de novo substitui a de hoje.")
    if st.button("🤖 Gerar a revisão da semana", key=f"rev_sem_{meta_id}", type="primary"):
        try:
            if not chave:
                raise RuntimeError("o app não encontrou a GEMINI_API_KEY nos Secrets")
            ini, fim, dados = dados_da_semana(conn, meta_id, df)
            with st.spinner("A IA está analisando a sua semana..."):
                texto = gemini_texto(prompt_revisao_semana(dados, nome_meta))
            hoje_txt = hoje_local().isoformat()
            conn.execute("DELETE FROM revisoes_ia WHERE meta_id = ? AND data = ?", (int(meta_id), hoje_txt))
            conn.execute("INSERT INTO revisoes_ia (meta_id, data, periodo, texto) VALUES (?, ?, ?, ?)",
                         (int(meta_id), hoje_txt, f"{ini:%d/%m} a {fim:%d/%m}", texto))
            conn.commit()
            avisar("Revisão da semana pronta.")
        except Exception as e:
            avisar(f"A revisão não foi gerada: {e}.", "error")
        st.rerun()
    if ultima:
        d = datetime.date.fromisoformat(ultima[0])
        with st.container(border=True):
            st.markdown(f"**Revisão de {d:%d/%m/%Y}** (período {ultima[1]})\n\n{ultima[2]}")
            st.caption("A IA pode errar: use como conselho e confira com os números acima.")
    anteriores = conn.execute("SELECT data, periodo, texto FROM revisoes_ia WHERE meta_id = ? ORDER BY id DESC LIMIT 12 OFFSET 1",
                              (int(meta_id),)).fetchall()
    if anteriores and st.toggle("📚 Ver revisões anteriores", key=f"rev_hist_{meta_id}"):
        for dt, per, txt in anteriores:
            st.markdown(f"---\n**{dt[8:10]}/{dt[5:7]}/{dt[:4]}** (período {per})\n\n{txt}")
    if st.toggle("🔎 Ver os dados que vão para a IA", key=f"rev_dados_{meta_id}"):
        st.code(dados_da_semana(conn, meta_id, df)[2], language=None)
    st.caption(f"🔑 Chave do Gemini: **encontrada** (modelo {modelo})." if chave else
               "🔑 Chave do Gemini: **não encontrada** nos Secrets do app.")

def analise_desempenho(conn, meta_id, hoje=None, cfg=None):
    """Tabela por matéria: questões, acerto, estimativa, pontos projetados, progresso e situação."""
    hoje = hoje or hoje_local()
    cfg = cfg or config_prova(conn, meta_id)
    if not cfg:
        return pd.DataFrame()
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    hoje_idx = _idx_de_data(inicio, hoje)
    ex = pd.read_sql_query("""SELECT m.nome AS materia, e.data, e.acertos, e.erros FROM exercicios e
                              JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                              WHERE m.meta_id = ?""", conn, params=(int(meta_id),))
    bl = pd.read_sql_query("""SELECT m.nome AS materia, t.semana, t.dia, t.status, t.minutos_planejados AS prev
                              FROM topicos t JOIN materias m ON t.materia_id = m.id
                              WHERE m.meta_id = ? AND t.semana IS NOT NULL""", conn, params=(int(meta_id),))
    bl["idx"] = (bl["semana"] - 1) * 7 + bl["dia"]
    corte14 = (hoje - datetime.timedelta(days=14)).isoformat()
    sim_ult = {}
    try:  # acertos nos 3 últimos simulados, por matéria
        for mat_s, sa_, sn_ in conn.execute("""SELECT si.materia, SUM(si.acertos), SUM(si.respondidas) FROM simulado_itens si
                WHERE si.simulado_id IN (SELECT id FROM simulados WHERE meta_id = ? ORDER BY data DESC, id DESC LIMIT 3)
                GROUP BY si.materia""", (int(meta_id),)).fetchall():
            sim_ult[mat_s] = (int(sa_ or 0), int(sn_ or 0))
    except Exception:
        pass
    linhas = []
    for materia, q in cfg["questoes"].items():
        e = ex[ex["materia"] == materia]
        a, n = int(e["acertos"].sum()), int(e["acertos"].sum() + e["erros"].sum())
        e14 = e[e["data"] >= corte14]
        a14, n14 = int(e14["acertos"].sum()), int(e14["acertos"].sum() + e14["erros"].sum())
        # com 20+ questões vale o acerto real; com menos, suaviza em direção a 50% (pouco dado engana)
        est = (a / n) if n >= MIN_QUESTOES_CONFIAVEL else (a + 0.5 * PESO_NEUTRO) / (n + PESO_NEUTRO)
        # NOVO (16/11/2026): os simulados (sem consulta) são o termômetro principal quando existem
        sa, sn = sim_ult.get(materia, (0, 0))
        if sn >= 5:
            est = 0.6 * ((sa + 2.5) / (sn + 5)) + 0.4 * est
        b = bl[bl["materia"] == materia]
        concl = int((b["status"] == "Concluído").sum())
        previstos = int((b["idx"] < hoje_idx).sum())
        if n == 0 and concl == 0:
            situacao = "⏳ ainda não começou"
        elif n + sim_ult.get(materia, (0, 0))[1] < MIN_QUESTOES_CONFIAVEL:
            situacao = "⚪ pouco dado"
        elif est >= 0.80:
            situacao = "🟢 forte: pode aliviar"
        elif est >= 0.60:
            situacao = "🟡 bom: manter"
        else:
            situacao = "🔴 fraco: reforçar"
        linhas.append({"materia": materia, "questoes_prova": q, "feitas": n, "acertos": a,
                       "pct": (a / n) if n else None, "pct_14d": (a14 / n14) if n14 >= 10 else None,
                       "estimativa": est, "pontos": q * est, "ganho": q * (1 - est),
                       "blocos_concluidos": concl, "blocos_total": len(b), "blocos_previstos": previstos,
                       "situacao": situacao, "sim_feitas": sim_ult.get(materia, (0, 0))[1],
                       "pct_sim": (sa / sn) if sn else None})
    return pd.DataFrame(linhas)

def ritmo_cronograma(conn, meta_id, hoje=None):
    """Blocos que já deveriam estar feitos (antes de hoje) e ainda estão pendentes, e blocos adiantados."""
    hoje = hoje or hoje_local()
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    hoje_idx = _idx_de_data(inicio, hoje)
    r = conn.execute("""SELECT
            SUM(CASE WHEN (t.semana-1)*7+t.dia < ? AND t.status != 'Concluído' THEN 1 ELSE 0 END),
            SUM(CASE WHEN (t.semana-1)*7+t.dia < ? AND t.status != 'Concluído'
                     THEN MAX(t.minutos_planejados - COALESCE(t.minutos_estudados,0), 0) ELSE 0 END),
            SUM(CASE WHEN (t.semana-1)*7+t.dia > ? AND t.status = 'Concluído' THEN 1 ELSE 0 END)
            FROM topicos t JOIN materias m ON t.materia_id = m.id WHERE m.meta_id = ? AND t.semana IS NOT NULL""",
        (hoje_idx, hoje_idx, hoje_idx, int(meta_id))).fetchone()
    return {"atrasados": int(r[0] or 0), "minutos_atrasados": int(r[1] or 0), "adiantados": int(r[2] or 0)}

def foco_sugerido(conn, meta_id):
    """Matéria em que um bloco de revisão rende mais pontos agora (só com dados suficientes)."""
    try:
        df = analise_desempenho(conn, meta_id)
    except Exception:
        return None
    if df.empty:
        return None
    ok = df[(df["feitas"] >= 10)]
    if ok.empty:
        return None
    return ok.sort_values("ganho", ascending=False).iloc[0].to_dict()

# -----------------------------------------------------------------------------
# NOVO (28/11/2026): REVISÃO DIRECIONADA PELOS PONTOS FRACOS
# Cada assunto estudado recebe uma "prioridade" a partir dos simulados (peso maior) e das questões do dia a dia.
# - erro com certeza pesa mais (conceito aprendido errado); acerto no chute conta quase como erro;
# - simulados recentes pesam mais (o último vale 1, o anterior 0,6, o outro 0,36...);
# - assunto com poucas questões é "puxado" para a média, para um erro isolado não distorcer;
# - assunto que não é revisado há muito tempo ganha prioridade no rodízio (nenhum fica esquecido).
# -----------------------------------------------------------------------------
REV_PESO_CERTEZA, REV_PESO_CHUTE, REV_PESO_DIA = 0.5, 0.75, 0.5
REV_RODIZIO_DIAS = 21

def _int0(x):
    """Inteiro seguro: vazio, None ou NaN viram 0 (simulados antigos não têm os campos de certeza)."""
    try:
        return 0 if x is None or pd.isna(x) else int(x)
    except Exception:
        return 0

def prioridades_revisao(conn, meta_id, hoje=None):
    """DataFrame por (matéria, assunto) estudado: questões, % de acerto, erros com certeza, chutes certos,
    domínio estimado (0 a 1), dias desde a última revisão e prioridade (maior = revisar antes)."""
    hoje = hoje or hoje_local()
    estudados = assuntos_estudados(conn, meta_id)
    linhas = {}
    def lin(m, a):
        return linhas.setdefault((m, a), {"materia": m, "assunto": a, "n": 0.0, "erro_ef": 0.0, "resp": 0, "ac": 0,
                                          "err_cert": 0, "chute_ok": 0, "n_sim": 0, "n_dia": 0})
    for m, lista in estudados.items():
        for a in lista:
            lin(m, a)
    # simulados (sem consulta)
    try:
        sims, itens = dados_simulados(conn, meta_id)
    except Exception:
        sims, itens = pd.DataFrame(), pd.DataFrame()
    if not sims.empty and not itens.empty:
        ordem = {int(sid): k for k, sid in enumerate(sims["id"])}
        ult = len(sims) - 1
        for _, r in itens.iterrows():
            resp = _int0(r["respondidas"])
            if resp <= 0:
                continue
            w = 0.6 ** (ult - ordem.get(int(r["simulado_id"]), 0))
            ac = _int0(r["acertos"])
            ce = max(0, _int0(r.get("certeza_resp")) - _int0(r.get("certeza_acertos")))
            ha = _int0(r.get("chute_acertos"))
            x = lin(r["materia"], r["assunto"])
            x["n"] += w * resp
            x["erro_ef"] += w * min(resp, (resp - ac) + REV_PESO_CERTEZA * ce + REV_PESO_CHUTE * ha)
            x["resp"] += resp; x["ac"] += ac; x["err_cert"] += ce; x["chute_ok"] += ha; x["n_sim"] += resp
    # questões do dia a dia (com material à mão): peso menor
    try:
        ex = pd.read_sql_query("""SELECT m.nome AS materia, t.nome AS topico, e.data, e.acertos, e.erros, e.detalhes
                                  FROM exercicios e
                                  JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                                  WHERE m.meta_id = ?""", conn, params=(int(meta_id),))
    except Exception:
        ex = pd.DataFrame()
    import json as _jsr
    conhecidos = {}   # matéria -> assuntos do cronograma (para casar os assuntos do quiz do caderno)
    try:
        for m_, a_map in mapa_assuntos_topicos(conn, meta_id).items():
            conhecidos[m_] = set(a_map)
    except Exception:
        pass
    for _, r in ex.iterrows():
        # NOVO (01/12/2026): caderno em quiz traz acertos POR ASSUNTO e certeza/chute — usa esse detalhe
        det = None
        if isinstance(r.get("detalhes"), str) and r["detalhes"].strip():
            try:
                det = _jsr.loads(r["detalhes"])
            except Exception:
                det = None
        if det and det.get("itens"):
            try:
                dias = (hoje - datetime.date.fromisoformat(str(r["data"])[:10])).days
            except Exception:
                dias = 0
            w = REV_PESO_DIA * (0.5 if dias > 30 else 1.0)
            assunto_top = limpar_nome_topico(r["topico"])
            for it in det["itens"]:
                resp, ac = _int0(it.get("resp")), _int0(it.get("ac"))
                if resp <= 0:
                    continue
                a = str(it.get("a", "")).strip()
                if a not in conhecidos.get(r["materia"], set()):
                    a = assunto_top.split(" | ")[0].strip() if assunto_top else a
                if not a or any(g in a.lower() for g in TOPICOS_GENERICOS):
                    continue
                ce = max(0, _int0(it.get("cresp")) - _int0(it.get("cac")))
                ha = _int0(it.get("hac"))
                x = lin(r["materia"], a)
                x["n"] += w * resp
                x["erro_ef"] += w * min(resp, (resp - ac) + REV_PESO_CERTEZA * ce + REV_PESO_CHUTE * ha)
                x["n_dia"] += resp; x["err_cert"] += ce; x["chute_ok"] += ha
            continue
        assunto = limpar_nome_topico(r["topico"])
        if not assunto or any(g in assunto.lower() for g in TOPICOS_GENERICOS):
            continue
        partes = [a.strip() for a in assunto.split(" | ") if a.strip()]
        ac, er = _int0(r["acertos"]), _int0(r["erros"])
        if ac + er <= 0 or not partes:
            continue
        try:
            dias = (hoje - datetime.date.fromisoformat(str(r["data"])[:10])).days
        except Exception:
            dias = 0
        w = REV_PESO_DIA * (0.5 if dias > 30 else 1.0) / len(partes)
        for a in partes:
            x = lin(r["materia"], a)
            x["n"] += w * (ac + er); x["erro_ef"] += w * er; x["n_dia"] += (ac + er)
    # NOVO (01/12/2026): refazer o caderno de erros mostra se o assunto melhorou (peso menor; não entra no % geral)
    try:
        tent = conn.execute("""SELECT e.materia, e.assunto, t.acertou FROM caderno_erros_tent t
                               JOIN caderno_erros e ON t.erro_id = e.id WHERE e.meta_id = ?""", (int(meta_id),)).fetchall()
    except Exception:
        tent = []
    conhec_t = conhecidos if "conhecidos" in dir() else {}
    for m_, a_, ok_ in tent:
        if not m_ or not a_:
            continue
        if conhec_t and a_ not in conhec_t.get(m_, set()) and (m_, a_) not in linhas:
            continue
        x = lin(m_, a_)
        w = REV_PESO_DIA * 0.5
        x["n"] += w; x["erro_ef"] += w * (0 if ok_ else 1)
    if not linhas:
        return pd.DataFrame()
    df = pd.DataFrame(linhas.values())
    df = df[df["materia"].isin(QUESTOES_PROVA_CFO.keys()) | df["materia"].isin(estudados.keys())]
    if df.empty:
        return df
    # última revisão direcionada de cada assunto
    try:
        rv = pd.read_sql_query("SELECT materia, assunto, MAX(data) AS ultima FROM revisao_assuntos WHERE meta_id = ? "
                               "GROUP BY materia, assunto", conn, params=(int(meta_id),))
        ult_rev = {(r["materia"], r["assunto"]): r["ultima"] for _, r in rv.iterrows()}
    except Exception:
        ult_rev = {}
    PRIOR, K = 0.6, 3.0
    peso_max = max(QUESTOES_PROVA_CFO.values())
    dom, dias_rev, prio = [], [], []
    for _, r in df.iterrows():
        d_ = (r["n"] * (1 - r["erro_ef"] / r["n"]) + K * PRIOR) / (r["n"] + K) if r["n"] > 0 else None
        u = ult_rev.get((r["materia"], r["assunto"]))
        try:
            dd = (hoje - datetime.date.fromisoformat(u[:10])).days if u else None
        except Exception:
            dd = None
        peso = (0.7 + 0.3 * QUESTOES_PROVA_CFO.get(r["materia"], 5) / peso_max)
        base = (1 - d_) if d_ is not None else (1 - PRIOR) * 0.8   # sem dados: prioridade média-baixa
        # recém-revisado perde prioridade por uns dias; esquecido há muito tempo ganha
        fator_tempo = 0.6 if (dd is not None and dd < 5) else (1.25 if (dd is None or dd >= REV_RODIZIO_DIAS) else 1.0)
        dom.append(d_); dias_rev.append(dd); prio.append(base * peso * fator_tempo)
    df["dominio"], df["dias_rev"], df["prioridade"] = dom, dias_rev, prio
    df["pct"] = df.apply(lambda r: (r["ac"] / r["resp"]) if r["resp"] else None, axis=1)
    return df.sort_values("prioridade", ascending=False).reset_index(drop=True)

def plano_revisao_direcionada(conn, meta_id, minutos, materia=None, hoje=None):
    """Plano do bloco de revisão: ~60% nos assuntos mais fracos, ~40% no rodízio dos que estão há mais tempo sem revisão."""
    df = prioridades_revisao(conn, meta_id, hoje)
    if df.empty:
        return None
    if materia:
        if materia not in set(df["materia"]):
            return None   # bloco de revisão de uma matéria sem assunto estudado ainda: fica a orientação fixa
        df = df[df["materia"] == materia]
    com_dado = df[df["n"] > 0]
    n_foco = 1 if minutos <= 30 else (2 if minutos <= 60 else (3 if minutos <= 120 else 4))
    n_rod = 1 if minutos <= 60 else 2
    # NOVO (28/12/2026): assunto revisado há menos de 3 dias (no bloco ou no 📌 Revisar hoje) cede a vez, se houver outro
    _rec = com_dado["dias_rev"].notna() & (com_dado["dias_rev"] < 3)
    fracos = com_dado[com_dado["dominio"] < 0.8]
    foco = fracos[~_rec.reindex(fracos.index, fill_value=False)].head(n_foco)
    if foco.empty:
        foco = fracos.head(n_foco)
    resto = df[~df.index.isin(foco.index)].copy()
    resto["_esq"] = resto["dias_rev"].fillna(9999)
    rodizio = resto.sort_values(["_esq", "prioridade"], ascending=[False, False]).head(n_rod)
    if foco.empty and rodizio.empty:
        return None
    min_foco = round(minutos * (0.6 if not foco.empty and not rodizio.empty else (1.0 if rodizio.empty else 0)))
    min_rod = minutos - min_foco
    return {"foco": foco.to_dict("records"), "rodizio": rodizio.to_dict("records"),
            "min_foco": min_foco, "min_rod": min_rod}

def _motivo_assunto(r):
    partes = []
    if r.get("resp"):
        partes.append(f"{r['ac']}/{r['resp']} ({r['ac'] / r['resp']:.0%}) nos simulados")
    if r.get("err_cert"):
        partes.append(f"{r['err_cert']} erro(s) com certeza")
    if r.get("chute_ok"):
        partes.append(f"{r['chute_ok']} acerto(s) no chute")
    if r.get("n_dia"):
        partes.append(f"{int(r['n_dia'])} questões do dia a dia")
    if not partes:
        partes.append("ainda sem questões registradas")
    dd = r.get("dias_rev")
    partes.append("nunca revisado aqui" if dd is None or pd.isna(dd) else f"última revisão há {int(dd)} dia(s)")
    return " · ".join(partes)

def pedido_bateria_revisao(plano, banca="Instituto AOCP", n=None):
    linhas = ["CADERNO DE QUESTÕES – REVISÃO DIRECIONADA – CFO CBMPE 2027",
              f"Claude, monte um caderno de revisão no estilo {banca}, no quiz interativo padrão (nome começando por "
              "\"Caderno Revisão\"). Nível médio e difícil, acima da prova. Use primeiro questões reais do banco (não usadas) "
              "e complete com inéditas. Não repita questões já entregues. No final, acertos por matéria e por assunto e o "
              "botão de copiar o resultado para eu colar no app.",
              "", "FOCO (pontos fracos – 2 de cada 3 questões):"]
    for r in plano["foco"]:
        linhas.append(f"• {r['materia']} – {r['assunto']} ({_motivo_assunto(r)})")
    linhas += ["", "RODÍZIO (manutenção – 1 de cada 3 questões):"]
    for r in plano["rodizio"]:
        linhas.append(f"• {r['materia']} – {r['assunto']}")
    n = n or (10 if plano["min_foco"] + plano["min_rod"] <= 30 else 20)
    linhas += ["", f"Quantidade: {n} questões. Nos erros com certeza, explique o conceito certo com um exemplo."]
    return "\n".join(linhas)

APOSTILAS_REVISAO_PATH = os.path.join(BASE_DIR, "apostilas_revisao.json")

def apostilas_revisao():
    """{(matéria, assunto): {url, titulo, data}} das apostilas de revisão publicadas (arquivo do repositório)."""
    try:
        with open(APOSTILAS_REVISAO_PATH, encoding="utf-8") as f:
            dados = _json_esc.load(f)
        return {(x["materia"], x["assunto"]): x for x in dados.get("itens", []) if x.get("url")}
    except Exception:
        return {}

def apostila_do_bloco_do_assunto(conn, meta_id, materia, assunto):
    """(título, link) do PDF da apostila do bloco em que o assunto foi estudado, se a orientação daquele bloco tiver um."""
    try:
        tid = mapa_assuntos_topicos(conn, meta_id).get(materia, {}).get(assunto)
        if not tid:
            return None
        nome = conn.execute("SELECT nome FROM topicos WHERE id = ?", (int(tid),)).fetchone()
        txt = buscar_orientacao(conn, materia, nome[0]) if nome else None
        m = _re.search(r"\[([^\]]+)\]\((https?://[^)\s]+\.pdf)\)", txt or "")
        return (m.group(1), m.group(2)) if m else None
    except Exception:
        return None

def _links_material(conn, meta_id, r, catalogo):
    links = []
    ap = catalogo.get((r["materia"], r["assunto"]))
    if ap:
        links.append(f"[📄 Apostila de revisão]({ap['url']})")
    bl = apostila_do_bloco_do_assunto(conn, meta_id, r["materia"], r["assunto"])
    if bl:
        links.append(f"[📘 Apostila do bloco]({bl[1]})")
    return " · ".join(links)

def pedido_apostila_revisao(plano, catalogo):
    faltam = [r for r in plano["foco"] + plano["rodizio"] if (r["materia"], r["assunto"]) not in catalogo]
    if not faltam:
        return None
    linhas = ["APOSTILA DE REVISÃO DIRECIONADA – CFO CBMPE 2027",
              "Claude, crie UMA apostila de revisão em PDF para CADA assunto abaixo (um PDF por assunto, para eu reaproveitar "
              "sempre que o assunto voltar à revisão). Formato de revisão, não de primeira leitura: 6 a 10 páginas, direto ao ponto, "
              "com o que o Instituto AOCP mais cobra, quadros-resumo, pegadinhas (A banca escreve × O certo é), mnemônicos, "
              "exemplos e 8 a 10 questões comentadas no final (do banco, não usadas; senão inéditas). Dê ênfase ao que os números "
              "mostram que eu erro. Depois, publique cada PDF no app (pasta docs/revisao) e registre no apostilas_revisao.json, "
              "para o link aparecer sozinho no quadro de revisão direcionada.", ""]
    for r in faltam:
        linhas.append(f"• {r['materia']} – {r['assunto']} ({_motivo_assunto(r)})")
    return "\n".join(linhas)

def secao_revisao_direcionada(conn, meta_id, row):
    """Mostra, dentro do bloco de revisão, o que revisar e por quê."""
    minutos = int(row["minutos_planejados"] or 30)
    materia = row["materia"] if row["materia"] in QUESTOES_PROVA_CFO else None
    plano = plano_revisao_direcionada(conn, meta_id, minutos, materia)
    if not plano:
        return False
    tid = int(row["id"])
    catalogo = apostilas_revisao()
    with st.container(border=True):
        st.markdown("🎯 **Revisão direcionada pelo seu desempenho** · este quadro é a orientação do bloco")
        st.caption("Montado na hora com os seus dados: blocos concluídos/parciais, questões do dia a dia, cadernos em quiz "
                   "e simulados. Muda quando você registra questões e quando toca em ✅ Revisei estes assuntos.")
        if plano["foco"]:
            st.markdown(f"**🔴 Pontos fracos – cerca de {plano['min_foco']} min**")
            for r in plano["foco"]:
                _lk = _links_material(conn, meta_id, r, catalogo)
                st.markdown(f"- **{r['materia']}** – {r['assunto']}  \n  <span style='color:gray;font-size:13px'>"
                            f"{_motivo_assunto(r)}</span>" + (f"  \n  {_lk}" if _lk else ""), unsafe_allow_html=True)
        if plano["rodizio"]:
            st.markdown(f"**🔁 Rodízio (para não esquecer) – cerca de {plano['min_rod']} min**")
            for r in plano["rodizio"]:
                _lk = _links_material(conn, meta_id, r, catalogo)
                st.markdown(f"- **{r['materia']}** – {r['assunto']}  \n  <span style='color:gray;font-size:13px'>"
                            f"{_motivo_assunto(r)}</span>" + (f"  \n  {_lk}" if _lk else ""), unsafe_allow_html=True)
        st.markdown("**Como fazer:** releia o material de cada assunto, refaça as questões que errou e resolva o quiz. "
                    "Erro com certeza = reveja a regra com calma.")
        ver_bt = st.toggle("📋 Pedido de questões (quiz)", key=f"revd_ped_{tid}")
        if ver_bt:
            _n_rev = st.select_slider("Quantidade de questões", options=[10, 20, 30, 40], key=f"revd_n_{tid}",
                                      value=10 if minutos <= 30 else 20)
            _ped_rev = pedido_bateria_revisao(plano, n=_n_rev)
            botao_copiar(_ped_rev, f"revd_{tid}")
            st.caption("Cole na conversa com o Claude. Depois do quiz, cole o resultado em 📥 Colar o resultado do caderno, "
                       "aqui no bloco.")
            if st.toggle("👀 Ver o texto do pedido", key=f"revd_ver_{tid}"):
                st.code(_ped_rev, language=None)
        ja = conn.execute("SELECT COUNT(*) FROM revisao_assuntos WHERE topico_id = ?", (tid,)).fetchone()[0]
        if ja:
            st.caption("✅ Você já registrou esta revisão; esses assuntos saem do topo da fila por alguns dias.")
        elif st.button("✅ Revisei estes assuntos", key=f"revd_ok_{tid}"):
            hoje_txt = hoje_local().isoformat()
            for tipo, lista in (("foco", plano["foco"]), ("rodizio", plano["rodizio"])):
                for r in lista:
                    conn.execute("INSERT INTO revisao_assuntos (meta_id, materia, assunto, data, topico_id, tipo) "
                                 "VALUES (?,?,?,?,?,?)", (int(meta_id), r["materia"], r["assunto"], hoje_txt, tid, tipo))
            conn.commit()
            avisar("Revisão registrada. O app vai priorizar outros assuntos nos próximos dias.")
            st.rerun()
    return True

def painel_pontos_fracos(conn, meta_id):
    """Tabela dos assuntos por prioridade de revisão (tela de Simulados)."""
    df = prioridades_revisao(conn, meta_id)
    if df.empty or (df["n"] > 0).sum() == 0:
        return
    st.subheader("🎯 Pontos fracos: o que revisar primeiro")
    st.caption("Junta os simulados (peso maior; os mais recentes valem mais) e as questões do dia a dia. Erro com certeza pesa "
               "mais; acerto no chute conta quase como erro. Os blocos de revisão usam esta fila: cerca de 60% do tempo nos "
               f"pontos fracos e 40% no rodízio, para nenhum assunto ficar mais de {REV_RODIZIO_DIAS} dias sem revisão.")
    mats = ["Todas"] + sorted(df["materia"].unique())
    esc = st.selectbox("Matéria:", mats, key=f"pf_mat_{meta_id}")
    v = df if esc == "Todas" else df[df["materia"] == esc]
    v = v[v["n"] > 0]
    tab = pd.DataFrame({
        "Matéria": v["materia"], "Assunto": v["assunto"],
        "Simulados": v.apply(lambda r: f"{r['ac']}/{r['resp']} ({r['ac'] / r['resp']:.0%})" if r["resp"] else "–", axis=1),
        "Erros c/ certeza": v["err_cert"].astype(int), "Chutes certos": v["chute_ok"].astype(int),
        "Domínio": v["dominio"].map(lambda x: ("🔴 " if x < 0.5 else "🟡 " if x < 0.75 else "🟢 ") + f"{x:.0%}"),
        "Última revisão": v["dias_rev"].map(lambda x: "nunca" if x is None or pd.isna(x) else f"há {int(x)} d"),
    })
    st.dataframe(tab.head(25), hide_index=True, use_container_width=True)
    sem = df[df["n"] == 0]
    if not sem.empty:
        st.caption(f"{len(sem)} assunto(s) estudado(s) ainda sem nenhuma questão registrada: entram no rodízio.")

def planejar_reta_final(conn, meta_id, df):
    """Redistribui os blocos de REVISÃO pendentes da reta final (semana 17 em diante) pelas matérias
    que mais podem render pontos. Direito com Direito, demais com demais; durações não mudam."""
    alvo = conn.execute("""SELECT t.id, t.nome, m.nome, t.minutos_planejados FROM topicos t JOIN materias m ON t.materia_id = m.id
                           WHERE m.meta_id = ? AND t.semana >= 17 AND t.status = 'Pendente'
                             AND COALESCE(t.minutos_estudados, 0) = 0
                           ORDER BY t.semana, t.dia, t.ordem""", (int(meta_id),)).fetchall()
    direito = set(BLOCOS_PROVA_CFO["Bloco III"])
    pools = {"direito": [], "demais": []}
    for tid, nome, materia, minutos in alvo:
        top = topico_sem_prefixo(nome)
        if materia in QUESTOES_PROVA_CFO and top.startswith("Revisão") and not top.startswith("Revisão leve"):
            pools["direito" if materia in direito else "demais"].append((tid, nome, materia, minutos))
    ganho = dict(zip(df["materia"], df["ganho"]))
    plano = []
    for grupo, blocos in pools.items():
        materias = [m for m in QUESTOES_PROVA_CFO if (m in direito) == (grupo == "direito")]
        usados = {m: 0 for m in materias}
        for tid, nome, materia_antiga, minutos in blocos:
            escolhida = max(materias, key=lambda m: ganho.get(m, 0) / (1 + usados[m]))
            usados[escolhida] += 1
            plano.append((tid, nome, materia_antiga, escolhida))
    return plano

def aplicar_reta_final(conn, meta_id, plano):
    ids = {nome: mid for mid, nome in conn.execute("SELECT id, nome FROM materias WHERE meta_id = ?", (int(meta_id),))}
    n = 0
    for tid, nome, antiga, nova in plano:
        if nova in ids:
            prefixo = nome.split(" · ", 1)[0]
            conn.execute("UPDATE topicos SET materia_id = ?, nome = ? WHERE id = ?",
                         (ids[nova], f"{prefixo} · Revisão dirigida pelo desempenho + questões AOCP", tid))
            n += 1
    conn.commit()
    return n


def blocos_atrasados(conn, meta_id, hoje=None):
    """Blocos de dias anteriores a hoje que não foram concluídos (no fim de semana: toda a semana que passou)."""
    hoje = hoje or hoje_local()
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    idx = _idx_de_data(inicio, hoje)
    return pd.read_sql_query("""
        SELECT t.id, t.nome, t.bloco, t.minutos_planejados, t.minutos_estudados, t.status, m.nome as materia, t.anotacao,
               (t.semana - 1) * 7 + t.dia AS idx
        FROM topicos t JOIN materias m ON t.materia_id = m.id
        WHERE m.meta_id = ? AND t.semana IS NOT NULL AND (t.semana - 1) * 7 + t.dia < ? AND t.status != 'Concluído'
        ORDER BY t.semana, t.dia, t.ordem""", conn, params=(int(meta_id), int(idx)))

DIAS_ABREV = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]

def blocos_do_dia(conn, meta_id, idx):
    return pd.read_sql_query("""
        SELECT t.id, t.nome, t.bloco, t.minutos_planejados, t.minutos_estudados, t.status, m.nome as materia, t.anotacao
        FROM topicos t JOIN materias m ON t.materia_id = m.id
        WHERE m.meta_id = ? AND t.semana IS NOT NULL AND (t.semana - 1) * 7 + t.dia = ?
        ORDER BY t.ordem""", conn, params=(int(meta_id), int(idx)))

def abas_por_dia(conn, meta_id, inicio, idx_ref, hoje, conteudo_hoje=None, dias_atras=3, dias_frente=2):
    """Abas: (Hoje) + até 3 dias anteriores COM pendência (+ 'Mais antigos') + próximos dias.
    Cada bloco aparece com o cartão completo (cronômetro, questões, concluir). Devolve True se algum cronômetro roda."""
    def data_do(idx):
        return inicio + datetime.timedelta(days=int(idx))
    atr = blocos_atrasados(conn, meta_id, hoje)
    dias_pend = sorted(atr["idx"].unique(), reverse=True) if not atr.empty else []
    recentes, antigos = dias_pend[:dias_atras], dias_pend[dias_atras:]
    abas = []  # (rótulo, tipo, dado)
    if conteudo_hoje is not None:
        abas.append(("📅 Hoje", "hoje", None))
    for idx in recentes:
        d = data_do(int(idx))
        rel = " (ontem)" if d == hoje - datetime.timedelta(days=1) else ""
        abas.append((f"⏪ {DIAS_ABREV[d.weekday()]} {d:%d/%m}{rel}", "passado", int(idx)))
    if antigos:
        abas.append(("⏪ Mais antigos", "antigos", None))
    futuros = []  # NOVO (01/11/2026): pula dias sem blocos (ex.: dia de serviço) e mostra os próximos com estudo
    for k in range(1, 10):
        if len(futuros) >= dias_frente:
            break
        idx = idx_ref + k - (0 if conteudo_hoje is not None else 1)
        if not blocos_do_dia(conn, meta_id, idx).empty:
            futuros.append(idx)
    for idx in futuros:
        d = data_do(idx)
        rel = {1: "amanhã", 2: "depois de amanhã"}.get((d - hoje).days, "")
        _cfg_esc = ler_escala(meta_id)
        _ic = (" " + TIPOS_DIA[tipo_do_dia(_cfg_esc, d)].split()[0]) if _cfg_esc["ativa"] else ""
        abas.append((f"⏩ {DIAS_ABREV[d.weekday()]} {d:%d/%m}{_ic}" + (f" ({rel})" if rel else ""), "futuro", idx))
    if not abas:
        st.success("🎉 Nada pendente: você está em dia!")
        return False
    if len(dias_pend) and not ler_escala(meta_id)["ativa"]:   # com escala, o quadro do dia já avisa (28/12/2026)
        st.caption(f"⏪ Há {len(atr)} bloco(s) pendente(s) de dias anteriores: veja nas abas ⏪. "
                   "Marque o que estudar (com o cronômetro e as questões); o que sobrar continua pendente.")
    rodando = False
    for aba, (rotulo, tipo, dado) in zip(st.tabs([r for r, _, _ in abas]), abas):
        with aba:
            if tipo == "hoje":
                rodando = conteudo_hoje() or rodando
            elif tipo == "passado":
                sub = atr[atr["idx"] == dado]
                st.caption(f"{len(sub)} bloco(s) deste dia ainda não concluído(s).")
                for _, row in sub.iterrows():
                    rodando = cartao_bloco(conn, row, meta_id) or rodando
            elif tipo == "antigos":
                sub = atr[atr["idx"].isin(antigos)]
                st.caption(f"{len(sub)} bloco(s) de dias mais antigos. Se forem muitos, use {onde_reorganizar(meta_id)} "
                           "para reorganizar o cronograma a partir de hoje.")
                for _, row in sub.iterrows():
                    rodando = cartao_bloco(conn, row, meta_id, mostrar_data=True, expandido=False) or rodando
            else:
                st.caption("Prévia do que vem por aí. Se sobrar tempo, você pode adiantar um bloco aqui mesmo.")
                for _, row in blocos_do_dia(conn, meta_id, dado).iterrows():
                    rodando = cartao_bloco(conn, row, meta_id, expandido=False) or rodando
    return rodando

# -----------------------------------------------------------------------------
# NOVO (03/11/2026): BANCO DE PROPOSTAS DE REDAÇÃO (modelo Instituto AOCP)
# -----------------------------------------------------------------------------
PROPOSTAS_PATH = os.path.join(BASE_DIR, "propostas_redacao.json")

@st.cache_data
def _ler_propostas(_mtime):
    import json as _jp
    with open(PROPOSTAS_PATH, encoding="utf-8") as f:
        return _jp.load(f)

def banco_propostas():
    try:
        return _ler_propostas(os.path.getmtime(PROPOSTAS_PATH))
    except Exception:
        return {"propostas": [], "instrucoes": [], "aviso": ""}

def propostas_feitas(conn):
    """Ids das propostas cujo tema já tem redação registrada."""
    temas = {(t or "").strip().lower() for (t,) in conn.execute("SELECT tema FROM redacoes").fetchall()}
    return {p["id"] for p in banco_propostas()["propostas"] if p["tema"].strip().lower() in temas}

def _mapa_propostas():
    try:
        return _json_esc.loads(get_config("redacao_proposta_por_bloco", "{}"))
    except Exception:
        return {}

def proposta_do_bloco(conn, topico_id, trocar=False):
    """Proposta da vez para um bloco de redação: fica fixa no bloco; a próxima é a primeira ainda não usada nem feita."""
    props = banco_propostas()["propostas"]
    if not props:
        return None
    mapa = _mapa_propostas()
    chave = str(int(topico_id))
    if chave in mapa and not trocar:
        return next((p for p in props if p["id"] == mapa[chave]), None)
    usadas = set(mapa.values()) | propostas_feitas(conn)
    atual = mapa.get(chave)
    candidatas = [p for p in props if p["id"] not in usadas] or [p for p in props if p["id"] != atual]
    if trocar and atual is not None:   # na troca, pega a próxima depois da atual
        depois = [p for p in candidatas if p["id"] > atual]
        candidatas = depois or candidatas
    escolhida = candidatas[0]
    mapa[chave] = escolhida["id"]
    set_config("redacao_proposta_por_bloco", _json_esc.dumps(mapa))
    return escolhida

def mostrar_proposta(p, chave):
    banco = banco_propostas()
    st.markdown(f"#### 📄 Proposta nº {p['id']}: {p['tema']}")
    st.caption(("🗂️ Tema REAL de prova: " if p["tipo"] == "real" else "🆕 ") + p["fonte"])
    if p["tipo"] == "real":
        st.write(f"**Textos motivadores originais:** {p['resumo_textos']}")
        st.markdown(f"[📎 Abrir a prova original (os textos estão lá)]({p['link']})")
    else:
        for t in p["textos"]:
            st.markdown(f"**{t['titulo']}**")
            st.markdown(f"> {t['texto']}")
    st.markdown(f"**Proposta de redação.** {p['comando']}")
    st.markdown("**Instruções:**\n" + "\n".join(f"- {i}" for i in banco.get("instrucoes", [])))
    if p["tipo"] != "real" and banco.get("aviso"):
        st.caption("ℹ️ " + banco["aviso"])
    if st.toggle("💡 Ideias de abordagem (veja só depois de planejar o seu texto)", key=f"dicas_{chave}"):
        st.markdown("\n".join(f"- {d}" for d in p["dicas"]))
    st.caption("Depois de escrever à mão, fotografe e envie ao Claude para a correção pelos critérios do edital; "
               "lance a nota em ✍️ Redações.")

def pedido_ficha_redacao(conn, p):
    """NOVO (20/12/2026): pedido da FICHA DE EVOLUÇÃO de redação (apostila viva), para copiar e colar no Claude.
    Leva a proposta do bloco e TODAS as correções já salvas (notas e texto da correção)."""
    linhas = ["FICHA DE EVOLUÇÃO DE REDAÇÃO – CFO CBMPE 2027",
              "Monte a minha ficha de evolução (apostila viva de redação), no padrão combinado: gráfico das notas, "
              "mapa dos erros que se repetem (com as etiquetas de erro), erros já vencidos, no máximo 3 focos para esta "
              "redação, treino de reescrita com frases minhas e repertório/esqueleto para o tema de hoje (sem escrever a "
              "redação por mim). Coloque o link no bloco de redação do app.", ""]
    if p:
        linhas += [f"PROPOSTA DE HOJE: nº {p['id']} – {p['tema']}", f"Fonte: {p.get('fonte', '')}"]
        if p.get("resumo_textos"):
            linhas.append(f"Textos motivadores: {p['resumo_textos']}")
        for t in p.get("textos") or []:
            linhas.append(f"{t.get('titulo', '')}: {t.get('texto', '')}")
        linhas.append("")
    regs = conn.execute("SELECT data, tema, linhas, a1, a2, a3, a4, total, zerada, motivo_zero, comentario "
                        "FROM redacoes ORDER BY data, id").fetchall()
    linhas.append(f"REDAÇÕES JÁ CORRIGIDAS: {len(regs)}")
    for i, r in enumerate(regs, 1):
        d = str(r[0] or "")
        dt = f"{d[8:10]}/{d[5:7]}/{d[:4]}" if len(d) >= 10 else d
        notas = " | ".join(f"A{k}=" + f"{(r[2 + k] or 0):g}".replace(".", ",") for k in range(1, 5))
        z = f" | ZERADA ({r[9]})" if r[8] else ""
        linhas += ["", f"=== Redação {i} – {dt} – {r[1]}",
                   f"Notas: {notas} | TOTAL=" + f"{(r[7] or 0):g}".replace(".", ",") + f"/30 | linhas={r[2]}{z}",
                   "Correção registrada:", (r[10] or "(sem texto da correção)").strip()]
    return "\n".join(linhas)

# -----------------------------------------------------------------------------
# NOVO (09/11/2026): REGISTRO DA CORREÇÃO DA REDAÇÃO (usado no bloco do dia e em ✍️ Redações)
# A correção do Claude termina com uma linha-código, por exemplo:
#   📋 PARA O APP: A1=6 | A2=6,5 | A3=5 | A4=5,5 | LINHAS=18 | ZERO=NÃO
# Colando a correção inteira no campo de comentário, o app lê as notas sozinho.
# -----------------------------------------------------------------------------
# Tabela 12.2 do edital (2º Tenente): pontuação máxima por aspecto
ASPECTOS_RED = [
    ("a1", "1. Tema, informatividade e argumentação", 8.0),
    ("a2", "2. Coesão e coerência", 8.0),
    ("a3", "3. Estrutura dissertativo-argumentativa", 7.0),
    ("a4", "4. Gramática (pontuação, grafia/legibilidade, concordância, regência, colocação)", 7.0),
]
NOTA_MAX_RED, NOTA_MIN_RED = 30.0, 9.0      # item 12.3, b
LINHAS_MIN_RED, LINHAS_MAX_RED = 15, 20     # item 12.6
MOTIVOS_ZERO_RED = ["Fuga ao tema", "Tipologia diferente de dissertação", "Desestruturação acentuada",
                    "Letra ilegível / espaçamento excessivo", "Identificação no texto", "Outro motivo do item 12.8"]

def ler_codigo_correcao(texto):
    """Procura a linha 'PARA O APP' na correção colada. Devolve dict com a1..a4, linhas, zero; ou None."""
    import re as _re
    if not texto:
        return None
    linha = next((l for l in texto.splitlines() if "PARA O APP" in l.upper()), None)
    if not linha:
        return None
    achado = {}
    for chave in ("A1", "A2", "A3", "A4", "LINHAS"):
        m = _re.search(chave + r"\s*[=:]\s*([0-9]+(?:[.,][0-9]+)?)", linha, _re.I)
        if m:
            achado[chave.lower()] = float(m.group(1).replace(",", "."))
    m = _re.search(r"ZERO\s*[=:]\s*(SIM|N[AÃ]O)", linha, _re.I)
    achado["zero"] = bool(m and m.group(1).upper() == "SIM")
    if not all(k in achado for k in ("a1", "a2", "a3", "a4")):
        return None
    for ch, _nome, mx in ASPECTOS_RED:
        if not (0 <= achado[ch] <= mx):
            return None
    return achado

def form_registrar_redacao(conn, chave, tema_padrao="", topico_id=None):
    """Formulário para lançar a correção de uma redação. Se topico_id vier, também conclui o bloco do dia."""
    with st.form(f"form_redacao_{chave}", clear_on_submit=True):
        st.markdown("**Jeito rápido:** cole abaixo a correção inteira que o Claude te devolveu. "
                    "O app lê as notas sozinho na linha **📋 PARA O APP** (não precisa preencher os números).")
        comentario = st.text_area("Correção do Claude (cole tudo aqui)", height=160, key=f"red_com_{chave}")
        c1, c2 = st.columns([1, 3])
        with c1:
            data_red = st.date_input("Data", value=hoje_local(), format="DD/MM/YYYY", key=f"red_dt_{chave}")
        with c2:
            tema = st.text_input("Tema da redação", value=tema_padrao, key=f"red_tema_{chave}")
        with st.expander("✍️ Preencher as notas à mão (só se a correção não tiver a linha 📋 PARA O APP)"):
            linhas = st.number_input("Linhas usadas na folha", min_value=0, max_value=40, value=20, step=1,
                                     key=f"red_lin_{chave}")
            zerada = st.checkbox("A redação levou nota ZERO (item 12.8)", key=f"red_zero_{chave}")
            notas = {}
            cols = st.columns(2)
            for i, (ch, nome, maximo) in enumerate(ASPECTOS_RED):
                with cols[i % 2]:
                    notas[ch] = st.number_input(f"{nome} (máx. {maximo:g})", min_value=0.0, max_value=maximo,
                                                value=0.0, step=0.25, key=f"red_{ch}_{chave}")
        motivo = st.selectbox("Motivo da nota zero (só se a redação zerou)", MOTIVOS_ZERO_RED, key=f"red_mot_{chave}")
        rotulo = "💾 Salvar a correção e concluir o bloco" if topico_id else "💾 Salvar redação"
        if st.form_submit_button(rotulo):
            lido = ler_codigo_correcao(comentario)
            if lido:
                notas = {ch: lido[ch] for ch, _n, _m in ASPECTOS_RED}
                zerada = lido["zero"]
                if "linhas" in lido:
                    linhas = int(lido["linhas"])
            if not tema.strip():
                avisar("Nada foi salvo: escreva o tema da redação.", "warning")
            elif not lido and sum(notas.values()) == 0 and not zerada:
                avisar("Nada foi salvo: não achei a linha 📋 PARA O APP na correção colada e as notas à mão "
                       "estão todas em zero. Cole a correção completa ou preencha as notas.", "warning")
            else:
                if zerada:
                    notas = {k: 0.0 for k in notas}
                total = round(sum(notas.values()), 2)
                try:
                    c = conn.cursor()
                    c.execute("""INSERT INTO redacoes (data, tema, linhas, a1, a2, a3, a4, total, zerada, motivo_zero, comentario)
                                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                              (data_red.isoformat(), tema.strip(), int(linhas), notas["a1"], notas["a2"], notas["a3"],
                               notas["a4"], total, 1 if zerada else 0, motivo if zerada else None, comentario.strip()))
                    conn.commit()
                    conf = conn.execute("SELECT total FROM redacoes WHERE id = ?", (c.lastrowid,)).fetchone()
                    if conf is not None and abs(conf[0] - total) < 0.001:
                        situacao = "ELIMINADO (abaixo de 9)" if total < NOTA_MIN_RED else "acima do mínimo"
                        origem = "lidas da correção colada" if lido else "digitadas à mão"
                        avisar(f"Salvo e conferido: \"{tema.strip()[:60]}\" com {total:g}/30 ({situacao}). "
                               f"Notas {origem}: {notas['a1']:g} + {notas['a2']:g} + {notas['a3']:g} + {notas['a4']:g}; "
                               f"{int(linhas)} linhas. Veja a evolução em ✍️ Redações.")
                        if topico_id:
                            bl = conn.execute("SELECT status, COALESCE(minutos_estudados,0), COALESCE(minutos_planejados,0) "
                                              "FROM topicos WHERE id = ?", (int(topico_id),)).fetchone()
                            if bl and bl[0] != "Concluído":
                                salvar_status_com_aviso(conn, topico_id, "Concluído", bl[1] if bl[1] > 0 else bl[2])
                    else:
                        avisar("O app tentou salvar, mas não encontrou o registro ao conferir. Tente de novo.", "error")
                except Exception as e:
                    avisar(f"NÃO foi salvo. Erro: {e}", "error")
            st.rerun()

# -----------------------------------------------------------------------------
# NOVO: CARTÃO DE BLOCO (usado nos blocos de hoje e nas pendências do fim de semana)
# Cronômetro + questões (acertos/erros) + concluir/parcial, tudo no mesmo lugar.
# Devolve True se o cronômetro deste bloco estiver rodando (a tela atualiza a cada segundo).
# -----------------------------------------------------------------------------
def _hms(seg):
    return f"{seg // 3600:02d}:{(seg % 3600) // 60:02d}:{seg % 60:02d}"

def mostrar_relogio(seg_restantes, rodando):
    """Relógio do bloco desenhado no aparelho (JavaScript). Conta sozinho, sem depender do servidor."""
    import streamlit.components.v1 as components
    components.html(f"""
<div id="r" style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#31333F">
  <div id="aviso" style="display:none;background:#e8f6ec;color:#176b34;padding:8px 10px;border-radius:8px;
       font-size:14px;margin-bottom:6px">🔔 Tempo previsto do bloco cumprido! O cronômetro continua contando o seu <b>tempo extra</b>.</div>
  <div style="font-size:30px;font-weight:700"><span id="ic">⏳</span>
    <code id="t" style="font-size:30px;background:#f0f2f6;padding:2px 8px;border-radius:6px"></code>
    <small id="ex" style="font-size:14px;font-weight:400"></small></div>
  <div id="st" style="font-size:13px;color:#666;margin-top:4px"></div>
</div>
<script>
const rodando = {str(bool(rodando)).lower()};
const fim = Date.now() + ({int(seg_restantes)} * 1000);   // momento em que o bloco termina
const p = n => String(n).padStart(2, "0");
const hms = s => p(Math.floor(s / 3600)) + ":" + p(Math.floor(s % 3600 / 60)) + ":" + p(s % 60);
function desenha() {{
  const resta = rodando ? Math.floor((fim - Date.now()) / 1000) : {int(seg_restantes)};
  const extra = resta < 0;
  document.getElementById("t").textContent = (extra ? "+" : "") + hms(Math.abs(resta));
  document.getElementById("ic").textContent = extra ? "⏱️" : "⏳";
  document.getElementById("ex").textContent = extra ? "(tempo extra)" : "";
  document.getElementById("aviso").style.display = extra ? "block" : "none";
  document.getElementById("st").textContent = rodando
    ? "▶️ Contando — pode apagar a tela ou sair da página: o tempo continua."
    : "⏸️ Parado — toque em ▶️ Iniciar / Continuar.";
}}
desenha();
if (rodando) {{
  setInterval(desenha, 1000);
  document.addEventListener("visibilitychange", desenha);  // atualiza na hora em que você volta
}}
</script>""", height=130)


# -----------------------------------------------------------------------------
# NOVO (20/11/2026): TEMPO RESOLVENDO QUESTÕES FORA DOS BLOCOS
# Cronômetro próprio da tela 📝 Questões (o início fica salvo no banco: não para se a tela apagar)
# e o tempo vira uma sessão de estudo (entra no total do dia, da semana e no desempenho).
# -----------------------------------------------------------------------------
def _relogio_crescente(seg_passados, rodando):
    import streamlit.components.v1 as components
    components.html(f"""
<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#31333F;font-size:28px;font-weight:700">⏱️
  <code id="t" style="font-size:28px;background:#f0f2f6;padding:2px 8px;border-radius:6px"></code>
  <div id="st" style="font-size:13px;font-weight:400;color:#666;margin-top:4px"></div></div>
<script>
const ini = Date.now() - ({int(seg_passados)} * 1000);
const p = n => String(n).padStart(2, "0");
function d() {{ const s = Math.max(0, Math.floor((Date.now() - ini) / 1000));
  document.getElementById("t").textContent = p(Math.floor(s/3600)) + ":" + p(Math.floor(s%3600/60)) + ":" + p(s%60);
  document.getElementById("st").textContent = "Contando: pode apagar a tela ou sair da página, o tempo continua."; }}
d(); setInterval(d, 1000); document.addEventListener("visibilitychange", d);
</script>""", height=80)

def cronometro_questoes(meta_id):
    """Mostra o cronômetro das questões e devolve os minutos contados (0 se parado)."""
    chave = f"cron_questoes_{meta_id}"
    ini_txt = get_config(chave, "")
    agora = datetime.datetime.now(ZoneInfo("America/Recife")).replace(tzinfo=None)
    minutos = 0
    with st.container(border=True):
        st.markdown("**⏱️ Tempo resolvendo questões**")
        if ini_txt:
            ini = datetime.datetime.fromisoformat(ini_txt)
            seg = max(0, int((agora - ini).total_seconds()))
            minutos = round(seg / 60)
            _relogio_crescente(seg, True)
            st.caption(f"Começou às {ini:%H:%M}. Ao salvar o resultado abaixo, o tempo entra junto e o cronômetro zera.")
            if st.button("⏹️ Zerar sem salvar", key="cronq_zerar"):
                set_config(chave, "")
                st.rerun()
        else:
            st.caption("Toque em ▶️ antes de começar as questões. Se esquecer, é só digitar os minutos na hora de salvar.")
            if st.button("▶️ Começar a contar", key="cronq_ini", type="primary"):
                set_config(chave, agora.isoformat(timespec="seconds"))
                st.rerun()
    return minutos

def gravar_tempo_questoes(conn, meta_id, topico_id, minutos, ref):
    """Grava o tempo como sessão de estudo de hoje e zera o cronômetro das questões."""
    minutos = int(minutos or 0)
    if minutos > 0:
        conn.execute("INSERT INTO sessoes (data, topico_id, minutos, origem, ref) VALUES (?, ?, ?, 'questoes', ?)",
                     (hoje_local().isoformat(), int(topico_id), minutos, ref))
        conn.commit()
    set_config(f"cron_questoes_{meta_id}", "")
    return minutos

def botao_copiar(texto, chave, rotulo="📋 Copiar pedido"):
    """NOVO (11/11/2026): botão grande de copiar, que funciona no celular (toque).
    Tenta a área de transferência moderna e, se o navegador bloquear, usa o método antigo."""
    import json as _j
    import streamlit.components.v1 as components
    t = _j.dumps(texto)
    components.html(f"""
    <button id="b" style="width:100%;padding:14px;font-size:17px;font-weight:600;border:none;border-radius:10px;
            background:#1F3A5F;color:#fff;cursor:pointer;">{rotulo}</button>
    <div id="m" style="text-align:center;font-family:sans-serif;font-size:14px;margin-top:6px;color:#2E7D32;"></div>
    <script>
    const txt = {t};
    const b = document.getElementById('b'), m = document.getElementById('m');
    function antigo() {{
        const a = document.createElement('textarea'); a.value = txt; a.setAttribute('readonly', '');
        a.style.position = 'fixed'; a.style.opacity = '0'; document.body.appendChild(a);
        a.focus(); a.select(); a.setSelectionRange(0, txt.length);
        let ok = false; try {{ ok = document.execCommand('copy'); }} catch (e) {{}}
        document.body.removeChild(a); return ok;
    }}
    function aviso(ok) {{
        if (ok) {{ m.style.color = '#2E7D32'; m.textContent = '✅ Copiado! Agora cole na conversa com o Claude.'; b.textContent = '✅ Copiado'; }}
        else {{ m.style.color = '#9B1C1C'; m.textContent = 'Não consegui copiar sozinho. Abra “Ver o texto do pedido” e copie manualmente.'; }}
        setTimeout(() => {{ b.textContent = '{rotulo}'; }}, 3000);
    }}
    b.addEventListener('click', () => {{
        if (navigator.clipboard && window.isSecureContext) {{
            navigator.clipboard.writeText(txt).then(() => aviso(true)).catch(() => aviso(antigo()));
        }} else {{ aviso(antigo()); }}
    }});
    </script>""", height=80)


# -----------------------------------------------------------------------------
# NOVO (17/11/2026): "O que estudei neste bloco" + análise da IA (Gemini)
# A chave fica nos Secrets do Streamlit, igual ao app do TAF: GEMINI_API_KEY (e, opcional, GEMINI_MODEL).
# -----------------------------------------------------------------------------
def _gemini_cfg():
    """(chave, modelo) ou (None, None). Aceita a chave no topo dos Secrets ou dentro de uma seção (ex.: [nuvem])."""
    try:
        chave = st.secrets.get("GEMINI_API_KEY")
        modelo = st.secrets.get("GEMINI_MODEL")
        if not chave:
            for sec in st.secrets.values():
                if hasattr(sec, "get") and sec.get("GEMINI_API_KEY"):
                    chave, modelo = sec.get("GEMINI_API_KEY"), modelo or sec.get("GEMINI_MODEL")
                    break
    except Exception:
        return None, None
    return (str(chave).strip(), str(modelo or "gemini-3.6-flash").strip()) if chave else (None, None)

def gemini_texto(prompt):
    """Manda o pedido ao Gemini e devolve o texto da resposta (ou levanta erro com explicação simples)."""
    chave, modelo = _gemini_cfg()
    if not chave:
        raise RuntimeError("a chave GEMINI_API_KEY não está nos Secrets do Streamlit")
    # NOVO (20/12/2026): o Google às vezes devolve 503 ("modelo sobrecarregado") ou 500/504 por alguns segundos.
    # O app tenta de novo sozinho (3 tentativas, esperando 3 s e depois 8 s) antes de mostrar erro.
    import time as _t
    r = None
    for _espera in (0, 3, 8):
        if _espera:
            _t.sleep(_espera)
        try:
            r = _req.post(f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
                          headers={"x-goog-api-key": chave}, timeout=90,  # 24/12/2026: chave no cabeçalho, não na URL
                          json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.3}})
        except _req.exceptions.RequestException:
            r = None
            continue
        if r.status_code not in (500, 502, 503, 504):
            break
    if r is None:
        raise RuntimeError("não consegui falar com o Gemini (sem conexão). Tente de novo em instantes")
    if r.status_code in (500, 502, 503, 504):
        raise RuntimeError("o Gemini está sobrecarregado agora (erro do Google, não do app). Tentei 3 vezes; "
                           "o que você escreveu já pode ser salvo em 💾 Salvar o que estudei. Tente analisar de novo daqui a alguns minutos")
    if r.status_code == 404:
        raise RuntimeError(f"o modelo '{modelo}' não foi encontrado. Ajuste GEMINI_MODEL nos Secrets")
    if r.status_code == 429:
        raise RuntimeError("limite de uso do Gemini atingido. Tente de novo daqui a alguns minutos")
    if r.status_code in (400, 401, 403):
        raise RuntimeError(f"o Google recusou o pedido ({r.status_code}). Confira se a GEMINI_API_KEY está correta")
    if r.status_code >= 400:
        raise RuntimeError(f"erro {r.status_code} do Gemini: {r.text[:150]}")
    try:
        return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"]).strip()
    except Exception:
        raise RuntimeError("a IA respondeu num formato inesperado. Tente de novo")

def registrar_estudado(conn, topico_id, texto):
    """Acrescenta ao registro do bloco: 'dd/mm: texto'. Devolve True se gravou."""
    texto = (texto or "").strip()
    if not texto:
        return False
    atual = conn.execute("SELECT estudado FROM topicos WHERE id = ?", (int(topico_id),)).fetchone()
    atual = (atual[0] or "").strip() if atual else ""
    novo = (atual + "\n" if atual else "") + f"{hoje_local():%d/%m}: {texto}"
    conn.execute("UPDATE topicos SET estudado = ? WHERE id = ?", (novo, int(topico_id)))
    conn.commit()
    return True

PREFIXO_BASE = "Base (fora do edital): "

def registrar_base(conn, meta_id, topico_id, texto, minutos):
    """NOVO (17/11/2026): estudo de BASE/pré-requisito que não é o conteúdo do edital do bloco.
    Cria um bloco concluído 'Base (fora do edital): ...' no mesmo dia, com o tempo usado (conta como estudo),
    e deixa o bloco original pendente, com o tempo previsto inteiro, para ser reencaixado no cronograma."""
    texto = (texto or "").strip()
    if not texto:
        raise ValueError("escreva em 📝 o que estudou de base")
    minutos = int(minutos or 0)
    if minutos <= 0:
        raise ValueError("informe quantos minutos usou")
    o = conn.execute("SELECT materia_id, semana, dia, ordem, bloco FROM topicos WHERE id = ?", (int(topico_id),)).fetchone()
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    hoje = hoje_local()
    idx = _idx_de_data(inicio, hoje)          # a base fica registrada HOJE, o dia em que foi estudada
    sem, dia = idx // 7 + 1, idx % 7
    cur = conn.execute("""INSERT INTO topicos (materia_id, nome, semana, dia, ordem, bloco, minutos_planejados,
                                               minutos_estudados, status, estudado)
                          VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'Pendente', ?)""",
                       (o[0], nome_topico_crono(sem, dia, PREFIXO_BASE + texto[:90], inicio), sem, dia,
                        (o[3] or 0), o[4], minutos, f"{hoje:%d/%m}: {texto}"))
    novo_id = cur.lastrowid
    salvar_status_topico(conn, novo_id, "Concluído", minutos)   # grava o tempo como estudo de hoje
    registrar_estudado(conn, topico_id, f"[base, fora do edital, {minutos} min] {texto}")
    conn.commit()
    return novo_id

def estudado_na_materia(conn, topico_id, limite=4):
    """Anotações de 'o que estudei' dos OUTROS blocos da mesma matéria (os mais recentes primeiro)."""
    return conn.execute("""SELECT t2.nome, t2.estudado FROM topicos t1 JOIN topicos t2 ON t2.materia_id = t1.materia_id
                           WHERE t1.id = ? AND t2.id != t1.id AND COALESCE(TRIM(t2.estudado), '') != ''
                           ORDER BY t2.semana DESC, t2.dia DESC, t2.ordem DESC LIMIT ?""",
                        (int(topico_id), limite)).fetchall()

def proximos_da_materia(conn, topico_id, limite=4):
    return [topico_sem_prefixo(n) for (n,) in conn.execute(
        """SELECT t2.nome FROM topicos t1 JOIN topicos t2 ON t2.materia_id = t1.materia_id
           WHERE t1.id = ? AND t2.id != t1.id AND t2.status != 'Concluído' AND t2.semana IS NOT NULL
             AND (t2.semana > t1.semana OR (t2.semana = t1.semana AND (t2.dia > t1.dia OR (t2.dia = t1.dia AND t2.ordem > t1.ordem))))
           ORDER BY t2.semana, t2.dia, t2.ordem LIMIT ?""", (int(topico_id), limite))]

GENERICOS_CRONO = ("Revisão", "Caderno de erros", "Questões AOCP", "questões AOCP", "Redação semanal", "Simulado",
                   "Só lei seca", "revisão e questões", "questões")

def assuntos_da_materia(conn, topico_id):
    """NOVO (20/11/2026): todos os assuntos da matéria no cronograma (um por assunto), com data, situação e o começo
    da orientação (que traz os itens do edital). Serve para a IA saber em que bloco cada assunto está."""
    m = conn.execute("""SELECT t.materia_id, mt.meta_id, mt.nome FROM topicos t JOIN materias mt ON t.materia_id = mt.id
                        WHERE t.id = ?""", (int(topico_id),)).fetchone()
    if not m:
        return []
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{m[1]}", CRONO_INICIO.isoformat()))
    grupos = {}
    for tid, nome, sem, dia, stt in conn.execute(
            """SELECT id, nome, semana, dia, status FROM topicos WHERE materia_id = ? AND semana IS NOT NULL
               ORDER BY semana, dia, ordem""", (m[0],)):
        base = topico_sem_prefixo(nome)
        for pre in ("Continuação: ", "Lei seca: "):
            if base.startswith(pre):
                base = base[len(pre):]
        if base.startswith(PREFIXO_BASE) or base.startswith(GENERICOS_CRONO):
            continue
        g = grupos.setdefault(base, {"data": inicio + datetime.timedelta(days=(sem - 1) * 7 + dia), "status": [],
                                     "nome": nome, "ids": []})
        g["status"].append(stt)
        g["ids"].append(tid)
    saida = []
    for base, g in grupos.items():
        situ = ("concluído" if all(x == "Concluído" for x in g["status"]) else
                "em andamento" if any(x in ("Concluído", "Parcial") for x in g["status"]) else "ainda não estudado")
        ori = " ".join((buscar_orientacao(conn, m[2], g["nome"]) or "").split())[:260]
        saida.append({"assunto": base, "data": g["data"], "situacao": situ, "orientacao": ori,
                      "este_bloco": int(topico_id) in g["ids"]})
    return saida

def prompt_analise_bloco(conn, row, orientacao, estudado):
    outros = estudado_na_materia(conn, row['id'])
    proximos = proximos_da_materia(conn, row['id'])
    mapa = assuntos_da_materia(conn, row['id'])
    mapa_txt = "\n".join(
        f"- {'[ESTE BLOCO] ' if a['este_bloco'] else ''}{a['assunto']} — {a['data']:%d/%m} — {a['situacao']}"
        + (f" — itens: {a['orientacao']}" if a['orientacao'] else "") for a in mapa) or "(sem lista)"
    return f"""Você é um professor experiente em preparação para concursos, especialista na banca Instituto AOCP.
O aluno se prepara para a prova de Oficial do Corpo de Bombeiros Militar de Pernambuco (CFO CBMPE, prova em 28/02/2027).

Matéria: {row['materia']}
Conteúdo previsto para este bloco (vem do edital): {topico_sem_prefixo(row['nome'])}
Orientação do bloco: {orientacao.strip() or 'nenhuma'}
Tempo previsto: {int(row['minutos_planejados'] or 0)} min · já registrados: {int(row['minutos_estudados'] or 0)} min · status: {row['status']}

O que o aluno escreveu que estudou NESTE bloco:
{estudado.strip() or '(nada registrado)'}

O que ele registrou ter estudado em outros blocos da mesma matéria:
{chr(10).join(f"- {topico_sem_prefixo(n)}: {e.strip()}" for n, e in outros) or '(nada registrado)'}

Próximos blocos desta matéria no cronograma: {'; '.join(proximos) or 'nenhum'}

TODOS OS ASSUNTOS DESTA MATÉRIA NO CRONOGRAMA (vêm do edital; data do bloco, situação e itens):
{mapa_txt}

Responda em português do Brasil, em no máximo 280 palavras, com estes títulos em negrito:
**🗂️ Classificação do que você estudou** — para CADA assunto que o aluno escreveu, uma linha com UMA etiqueta:
  "📘 Edital deste bloco", "📗 Edital de outro bloco: <assunto> (<data>)" ou "🧱 Base fora do edital (ajuda em: <assunto>)".
  Use a lista acima para decidir; se um assunto não aparece em nenhum item da lista, é base ou não tem relação (diga qual).
**✅ O que você já cobriu** (do conteúdo previsto do bloco)
**⏳ O que falta neste bloco**
**🧩 Base e ordem sugerida** (se o que ele estudou é pré-requisito, diga se foi uma boa escolha e a ordem para seguir)
**➡️ Próxima sessão** (o que estudar, em quantos minutos, e quantas questões fazer)
**📌 Botão sugerido:** escolha UM e justifique em uma frase:
  "✅ Concluí" (estudou os itens do edital deste bloco), "⏳ Fiz parte" (estudou só parte deles),
  "🧱 Estudei a base" (gastou o tempo com base fora do edital e os itens deste bloco ficaram para depois) ou
  "📆 Hoje não" (ainda não estudou nada deste bloco). Se estudou assunto de OUTRO bloco do edital, diga que esse
  outro bloco pode ficar mais leve quando chegar a data dele.

Regras: não invente conteúdo de edital nem números da prova; baseie-se só no conteúdo previsto e na orientação acima.
Registros marcados como [base, fora do edital] são estudo de PRÉ-REQUISITO escolhido pelo aluno (ex.: bases moleculares
antes de citologia): trate como base legítima, diga se de fato ajuda o conteúdo do edital e NÃO os conte como conteúdo
do bloco coberto. Só sugira "✅ Concluí" se os itens do conteúdo previsto foram estudados. Se algo estudado não tiver
relação com o conteúdo do bloco, diga com franqueza. Seja direto, sem elogios vazios.
LIVROS E MATERIAIS: se o aluno citar um livro, apostila, aula ou PDF só pelo nome, número de capítulo, página ou aula,
SEM dizer quais assuntos estudou, NÃO suponha o conteúdo (capítulos mudam de edição para edição). Nesse caso, comece a
resposta com "**📖 Faltam os assuntos:** escreva em 📝 os títulos do sumário que você estudou (ex.: água, sais minerais,
glicídios) para eu analisar com precisão." e analise apenas o que estiver escrito com clareza."""

def texto_pedido_caderno(row, orientacao="", anot="", n_questoes=40, estudado=""):
    """NOVO (10/11/2026): monta o texto que o usuário copia e cola no Claude para receber o caderno em PDF."""
    nome = str(row['nome'])
    conteudo = nome.split(' · ', 1)[-1]
    data_txt = ""
    if ' · ' in nome:
        partes = nome.split(' · ', 1)[0].split()
        data_txt = partes[-1] if partes else ""
    linhas = [
        "CADERNO DE QUESTÕES",
        f"Matéria: {row['materia']}",
        f"Assunto estudado: {conteudo}",
    ]
    if anot and str(row['status']) != "Concluído":
        linhas.append(f"Estudei só até: {anot}")
    if estudado:
        linhas.append("O que estudei de fato (minhas anotações, inclua também estes conteúdos): "
                      + " | ".join(l.strip() for l in str(estudado).splitlines() if l.strip()))
    if orientacao:
        linhas.append(f"Orientação do bloco (recorte de artigos/itens): {orientacao.strip()}")
    linhas += [
        f"Quantidade: {n_questoes} questões, níveis fácil, médio e difícil",
        f"Bloco: {row['bloco']}" + (f" de {data_txt}" if data_txt else ""),
        "",
        "Prioridade para questões de provas reais (de preferência Instituto AOCP); se faltarem, complete com questões "
        "elaboradas no estilo AOCP, marcadas como tal. Respeite só o que eu estudei e o que o edital do CFO CBMPE cobra. "
        "Gabarito e comentários no final, no padrão dos meus cadernos.",
    ]
    return "\n".join(linhas)


def cartao_bloco(conn, row, meta_id, mostrar_data=False, expandido=None):
    """Cartão do bloco. NOVO (17/11/2026): layout enxuto — o essencial no topo, os 4 desfechos numa linha
    (Concluí · Fiz parte · Base · Hoje não) e o restante recolhido em '➕ Mais opções'."""
    topico_id = int(row['id'])
    minutos_plan = int(row['minutos_planejados'] or 0)
    concluido = row['status'] == "Concluído"
    icone = "✅" if concluido else ("⏳" if row['status'] == "Parcial" else "📖")
    data_txt = (row['nome'].split(' · ', 1)[0][4:] + " · ") if mostrar_data and ' · ' in row['nome'] else ""
    titulo = f"{icone} {data_txt}**{row['bloco']} · {row['materia']}** | {minutos_plan} min"
    if mostrar_data:
        titulo += f" · {row['nome'].split(' · ', 1)[-1][:60]}"
    with st.expander(titulo, expanded=(not concluido) if expandido is None else expandido):
        # ---------------- 1. o que estudar ----------------
        st.markdown(f"**Conteúdo:** {row['nome'].split(' · ', 1)[-1]}")
        _itens_ed = edital_cfo.itens_do_bloco(row['materia'], row['nome'])  # NOVO (21/11/2026)
        if _itens_ed:
            st.caption("📘 **Itens do edital que este bloco cobre:** " + " · ".join(_itens_ed))
        anot = row.get('anotacao') if hasattr(row, 'get') else None
        anot = anot.strip() if isinstance(anot, str) else ""
        if anot and not concluido:
            st.warning(f"📍 **Onde você parou:** {anot}")
        orientacao = buscar_orientacao(conn, row['materia'], row['nome'])
        # NOVO (28/11/2026): nos blocos de revisão, o quadro "Revisão direcionada" substitui a orientação fixa
        _rev_dir = (_bloco_de_revisao(row['materia'], topico_sem_prefixo(row['nome'])) and row['materia'] != SIM)
        if orientacao and not (_rev_dir and not concluido):
            st.info("📌 **Orientação**\n\n" + orientacao)
        _prop = None
        if row['materia'] == RED:
            _prop = proposta_do_bloco(conn, topico_id)
            if _prop:
                if st.toggle(f"📄 Ver a proposta de redação de hoje: {_prop['tema'][:70]}", key=f"prop_tg_{topico_id}"):
                    with st.container(border=True):
                        mostrar_proposta(_prop, f"bl_{topico_id}")
                        if st.button("🔄 Trocar por outra proposta", key=f"prop_troca_{topico_id}"):
                            proposta_do_bloco(conn, topico_id, trocar=True)
                            st.rerun()
            # NOVO (20/12/2026): ficha de evolução (apostila viva de redação) antes de escrever
            if not concluido and st.toggle("📈 Pedir a ficha de evolução (leia antes de escrever)", key=f"ficha_tg_{topico_id}"):
                st.caption("Toque em copiar e cole na conversa com o Claude. O pedido já leva a proposta de hoje e todas "
                           "as suas correções anteriores. A ficha volta em PDF, com o link aqui no bloco (📈).")
                botao_copiar(pedido_ficha_redacao(conn, _prop), f"ficha_{topico_id}", "📋 Copiar pedido da ficha de evolução")
        _quadro_rev = False
        if not concluido and _rev_dir:
            try:
                _ok_rd = secao_revisao_direcionada(conn, meta_id, row)   # NOVO (28/11/2026)
                _quadro_rev = bool(_ok_rd)
            except Exception as _e:
                _ok_rd = False
                st.caption(f"(Revisão direcionada indisponível: {_e})")
            try:   # NOVO (01/12/2026): caderno de erros dentro do bloco de revisão
                with st.container(border=True):
                    _mat_e = row['materia'] if row['materia'] in QUESTOES_PROVA_CFO else None
                    quiz_caderno_erros(conn, meta_id, f"bl{topico_id}", materia=_mat_e,
                                       recentes_dias=None if _mat_e else 7,
                                       limite=max(5, int(row['minutos_planejados'] or 30) // 3))
            except Exception as _e2:
                st.caption(f"(Caderno de erros indisponível: {_e2})")
            if not _ok_rd:
                st.caption("🎯 A revisão direcionada ainda não tem dados desta matéria (questões, cadernos ou simulados "
                           "registrados em assuntos já estudados). Por isso vale a orientação fixa abaixo.")
            if not _ok_rd and orientacao:
                st.info("📌 **Orientação**\n\n" + orientacao)
            if not _ok_rd:
                _foco = foco_sugerido(conn, meta_id)
                if _foco:
                    st.success(f"🧠 **Foco sugerido pelo seu desempenho:** {_foco['materia']} "
                               f"({_foco['pct']:.0%} de acerto em {int(_foco['feitas'])} questões).")
        _reg = conn.execute("SELECT estudado, analise_ia FROM topicos WHERE id = ?", (topico_id,)).fetchone() or (None, None)
        estudado_txt = (_reg[0] or "").strip()
        _anal = (_reg[1] or "").strip()

        # ---------------- 2. cronômetro ----------------
        q_ja = conn.execute("SELECT COALESCE(SUM(acertos),0), COALESCE(SUM(erros),0) FROM exercicios WHERE topico_id = ?",
                            (topico_id,)).fetchone()
        st.caption(f"Status: **{row['status']}** · {int(row['minutos_estudados'] or 0)} min registrados"
                   + (f" · {q_ja[0] + q_ja[1]} questões ({q_ja[0]} acertos)" if q_ja[0] + q_ja[1] else "")
                   + (" · 📝 tem anotação" if estudado_txt else "") + (" · 🤖 tem análise da IA" if _anal else ""))
        minutos_reg = int(row['minutos_estudados'] or 0)
        base_seg = ((minutos_plan - minutos_reg) if row['status'] == "Parcial" and 0 < minutos_reg < minutos_plan
                    else minutos_plan) * 60
        timer_data = get_timer_state(topico_id, base_seg)
        seg_restantes = timer_data['restante']
        # o relógio roda no próprio aparelho (não para quando a tela apaga ou a internet cai)
        mostrar_relogio(seg_restantes, timer_data['status'] == 'RODANDO')
        if seg_restantes < 0 and -seg_restantes >= 3600:
            st.warning("⚠️ Já passou 1 hora além do previsto. Se esqueceu o cronômetro ligado, toque em ⏸️ Pausar "
                       "ou 🔄 Zerar; os minutos também podem ser corrigidos em 🗓️ Cronograma.")
        _usado = timer_data['status'] != 'STOPPED'   # NOVO (28/12/2026): 🔄 Zerar só depois que o cronômetro foi usado
        c1, c2, c3 = st.columns(3) if _usado else (*st.columns(2), None)
        with c1:
            if st.button("▶️ Iniciar / Continuar", key=f"cr_start_{topico_id}"):
                set_timer_start(topico_id, seg_restantes)
                st.rerun()
        with c2:
            if st.button("⏸️ Pausar", key=f"cr_pause_{topico_id}"):
                set_timer_pause(topico_id, seg_restantes)
                st.rerun()
        if c3 is not None:
            with c3:
                if st.button("🔄 Zerar", key=f"cr_reset_{topico_id}"):
                    set_timer_stop(topico_id)
                    st.rerun()
        minutos_cronometrados = max(0, round((base_seg - seg_restantes) / 60)) if timer_data['status'] != 'STOPPED' else 0
        minutos_ja = int(row['minutos_estudados'] or 0)

        # ---------------- 3. antes de marcar (questões / redação / onde parei) ----------------
        versao = st.session_state.get(f"q_ver_{topico_id}", 0)
        e_redacao = row['materia'] == RED
        if e_redacao:
            # bloco de redação não tem questões; registra a CORREÇÃO (notas do edital)
            q_total = q_erros = 0
            _ja_red = None
            if _prop:
                _ja_red = conn.execute("SELECT total, data FROM redacoes WHERE lower(trim(tema)) = lower(trim(?)) "
                                       "ORDER BY id DESC LIMIT 1", (_prop['tema'],)).fetchone()
            if _ja_red:
                st.success(f"✍️ Correção desta redação já registrada: **{_ja_red[0]:g}/30** "
                           f"({_ja_red[1][8:10]}/{_ja_red[1][5:7]}). Veja a evolução em ✍️ Redações.")
            else:
                st.caption("✍️ Escreva à mão no tempo do cronômetro, fotografe e envie ao Claude pedindo a correção. "
                           "Depois cole a resposta em 📥 abaixo: o app guarda a nota e conclui o bloco.")
                if st.toggle("📥 Registrar a correção agora", key=f"red_tg_{topico_id}"):
                    form_registrar_redacao(conn, f"bl_{topico_id}", _prop['tema'] if _prop else "", topico_id)
        else:
            # NOVO (01/12/2026): no bloco, as questões entram só pelo 📥 resultado do quiz (lançamento à mão: tela 📝 Questões)
            q_total = q_erros = 0
        onde_parei = anot
        if not concluido and not e_redacao:
            onde_parei = st.text_input("📍 Onde parei (só se não terminou: art. 18, página 40, vídeo 3...)",
                                       value=anot, key=f"anot_{topico_id}")

        def _gravar_questoes():
            """Grava as questões digitadas (se houver). Devolve texto para o aviso, ou None se houve erro."""
            if q_total == 0:
                return ""
            if q_erros > q_total:
                avisar("Questões NÃO registradas: há mais erros do que questões feitas.", "error")
                return None
            conn.execute("INSERT INTO exercicios (data, topico_id, acertos, erros) VALUES (?, ?, ?, ?)",
                         (hoje_local().isoformat(), topico_id, int(q_total - q_erros), int(q_erros)))
            conn.commit()
            st.session_state[f"q_ver_{topico_id}"] = versao + 1  # limpa os campos
            return f" Questões: {q_total - q_erros} acertos e {q_erros} erros registrados."

        def _salvar_estudado_digitado():
            """Se escreveu em '📝 O que estudei' e não salvou, salva junto ao concluir/parcial."""
            ver_e = st.session_state.get(f"est_ver_{topico_id}", 0)
            if registrar_estudado(conn, topico_id, st.session_state.get(f"est_txt_{topico_id}_{ver_e}", "")):
                st.session_state[f"est_ver_{topico_id}"] = ver_e + 1

        # NOVO (01/12/2026): resultado do caderno em quiz, à vista no cartão (não precisa abrir Mais opções)
        if not e_redacao:
            _cad = conn.execute("""SELECT COUNT(*), COALESCE(SUM(acertos), 0), COALESCE(SUM(acertos + erros), 0)
                                   FROM exercicios WHERE topico_id = ? AND detalhes IS NOT NULL""", (topico_id,)).fetchone()
            if _cad[0]:
                st.success(f"📥 Caderno lançado neste bloco: {_cad[1]}/{_cad[2]} "
                           f"({round(100 * _cad[1] / max(1, _cad[2]))}%). Ele já conta nas suas questões.")
            if st.toggle("📥 Colar o resultado do caderno (quiz)", key=f"cadimp_tg_{topico_id}",
                         help="Depois do quiz, toque em 📋 Copiar resultado e cole aqui. Entra nas questões do dia a dia "
                              "(simulado fica à parte)."):
                with st.container(border=True):
                    importar_caderno_ui(conn, meta_id, pd.DataFrame({"id": [int(topico_id)], "nome": [row["nome"]]}),
                                        f"bl{topico_id}", topico_fixo=int(topico_id))
                    historico_cadernos(conn, [int(topico_id)], f"bl{topico_id}")

        # ---------------- 4. os 4 desfechos ----------------
        pode_base = (not concluido and not e_redacao
                     and not topico_sem_prefixo(row['nome']).startswith(PREFIXO_BASE))
        if not concluido:
            st.markdown("**Como foi este bloco?**")
            d1, d2, d3, d4 = st.columns(4)
        else:
            d1, d2 = st.columns(2)
            d3 = d4 = None
        with d1:
            if st.button("✅ Concluí", key=f"cr_conc_{topico_id}", type="primary" if not concluido else "secondary",
                         width="stretch", help="Estudei o conteúdo do edital deste bloco."):
                _salvar_estudado_digitado()
                txt = _gravar_questoes()
                if txt is not None:
                    if minutos_cronometrados > 0:
                        minutos = minutos_ja + minutos_cronometrados
                    else:
                        minutos = minutos_ja if minutos_ja > 0 else minutos_plan
                    salvar_status_com_aviso(conn, topico_id, "Concluído", minutos)
                    if txt:
                        st.session_state.setdefault("_avisos", []).append(("success", txt.strip()))
                    set_timer_stop(topico_id)
                st.rerun()
        with d2:
            if st.button("⏳ Fiz parte", key=f"cr_parc_{topico_id}", width="stretch",
                         help="Estudei só uma parte do conteúdo do edital. Anote em 📍 onde parou."):
                _salvar_estudado_digitado()
                txt = _gravar_questoes()
                if txt is not None:
                    conn.execute("UPDATE topicos SET anotacao = ? WHERE id = ?", ((onde_parei or "").strip() or None, topico_id))
                    conn.commit()
                    salvar_status_com_aviso(conn, topico_id, "Parcial", minutos_ja + minutos_cronometrados)
                    if (onde_parei or "").strip():
                        st.session_state.setdefault("_avisos", []).append(("success", f"📍 Anotado: {onde_parei.strip()}"))
                    if txt:
                        st.session_state.setdefault("_avisos", []).append(("success", txt.strip()))
                    set_timer_stop(topico_id)
                st.rerun()
        if d3 is not None:
            with d3:
                if pode_base and st.button("🧱 Estudei a base", key=f"base_abrir_{topico_id}", width="stretch",
                                           help="Estudei um pré-requisito fora do edital: o tempo conta, e o bloco continua."):
                    st.session_state[f"base_aberto_{topico_id}"] = not st.session_state.get(f"base_aberto_{topico_id}", False)
                    st.rerun()
            with d4:
                if st.button("📆 Hoje não", key=f"cr_adiar_{topico_id}", width="stretch",
                             help="Tira o bloco de hoje e encaixa mais adiante. Nada é apagado."):
                    try:
                        if minutos_cronometrados > 0:   # o que já cronometrou não se perde
                            salvar_status_com_aviso(conn, topico_id, "Parcial", minutos_ja + minutos_cronometrados)
                        set_timer_stop(topico_id)
                        nova = adiar_bloco(conn, meta_id, topico_id)
                        avisar(f"📆 Bloco adiado: \"{row['materia']}\" agora está em {DIAS_ABREV[nova.weekday()]} {nova:%d/%m}."
                               + (" Se mudar de ideia, use ↩️ Desfazer no topo de 📅 Hoje (vale só hoje)."
                                  if escala_ativa(meta_id) else ""))
                    except Exception as e:
                        avisar(f"NÃO foi adiado. Erro: {e}", "error")
                    st.rerun()

        # formulário da base (abre ao tocar em 🧱)
        if pode_base and st.session_state.get(f"base_aberto_{topico_id}"):
            with st.container(border=True):
                st.markdown("🧱 **Estudo de base (pré-requisito fora do edital)**")
                st.caption("O tempo conta como estudo de hoje, num registro à parte. ESTE bloco continua pendente com o "
                           "tempo inteiro e o app reencaixa ele no cronograma.")
                txt_base = st.text_area("O que você estudou de base", key=f"base_txt_{topico_id}", height=80,
                                        placeholder="Ex.: bases moleculares da vida: água, sais minerais, glicídios, lipídios.")
                b1, b2, b3 = st.columns([1, 1, 1])
                min_base = b1.number_input("Minutos usados", min_value=0, max_value=600,
                                           value=int(minutos_cronometrados or minutos_plan), step=5,
                                           key=f"base_min_{topico_id}")
                with b2:
                    st.write("")
                    if st.button("✔️ Registrar base", key=f"base_btn_{topico_id}", type="primary"):
                        try:
                            registrar_base(conn, meta_id, topico_id, txt_base, min_base)
                            set_timer_stop(topico_id)
                            st.session_state[f"base_aberto_{topico_id}"] = False
                            avisar(f"🧱 Base registrada: {int(min_base)} min contados como estudo de hoje. O bloco "
                                   f"\"{topico_sem_prefixo(row['nome'])[:50]}\" continua pendente e será reencaixado "
                                   "(amanhã o app reorganiza sozinho, ou toque em 📆 Hoje não para adiar já).")
                        except Exception as e:
                            avisar(f"NÃO foi registrado: {e}.", "error")
                        st.rerun()
                with b3:
                    st.write("")
                    if st.button("Cancelar", key=f"base_cancel_{topico_id}"):
                        st.session_state[f"base_aberto_{topico_id}"] = False
                        st.rerun()

        # ---------------- 5. mais opções ----------------
        if st.toggle("➕ Mais opções (o que estudei e IA · " + ("" if (_quadro_rev or e_redacao) else "pedido de questões · ")
                     + "orientação)", key=f"mais_{topico_id}"):
            with st.container(border=True):
                # 📝 o que estudei + IA
                _outros = estudado_na_materia(conn, topico_id, 2) if not concluido else []
                if _outros:
                    st.caption("📚 **Você já registrou nesta matéria:** " + " · ".join(
                        f"{topico_sem_prefixo(n)[:40]}: {e.strip().splitlines()[-1][7:][:120]}" for n, e in _outros))
                st.markdown("**📝 O que estudei neste bloco**")
                if estudado_txt:
                    st.markdown("\n".join(f"- {l}" for l in estudado_txt.splitlines() if l.strip()))
                ver_e = st.session_state.get(f"est_ver_{topico_id}", 0)
                novo_est = st.text_area("Escreva o que você estudou (assuntos, páginas, aulas, dúvidas)",
                                        key=f"est_txt_{topico_id}_{ver_e}", height=90,
                                        placeholder="Ex.: Amabis & Martho, vol. 1, cap. 3 – A química da vida: água, sais "
                                                    "minerais, glicídios, lipídios, proteínas. (Se citar livro ou aula, "
                                                    "escreva também os assuntos do sumário.)")
                st.caption("Escreva do seu jeito. Em 🤖 Analisar, a IA classifica cada assunto (📘 edital deste bloco, "
                           "📗 edital de outro bloco ou 🧱 base fora do edital) e diz qual botão faz sentido tocar.")
                e1, e2 = st.columns(2)
                with e1:
                    if st.button("💾 Salvar o que estudei", key=f"est_salvar_{topico_id}"):
                        try:
                            if registrar_estudado(conn, topico_id, novo_est):
                                st.session_state[f"est_ver_{topico_id}"] = ver_e + 1
                                avisar("Registro salvo. Ele entra no pedido do caderno de questões e na análise da IA.")
                            else:
                                avisar("Nada foi salvo: escreva o que estudou.", "warning")
                        except Exception as e:
                            avisar(f"NÃO foi salvo. Erro: {e}", "error")
                        st.rerun()
                with e2:
                    if st.button("🤖 Analisar com a IA", key=f"est_ia_{topico_id}"):
                        try:
                            if _gemini_cfg()[0] is None:
                                raise RuntimeError("o app não encontrou a GEMINI_API_KEY nos Secrets. Confira se a linha "
                                                   "foi colada no começo dos Secrets, entre aspas, e salva")
                            if novo_est.strip():
                                registrar_estudado(conn, topico_id, novo_est)
                                st.session_state[f"est_ver_{topico_id}"] = ver_e + 1
                            tudo = conn.execute("SELECT estudado FROM topicos WHERE id = ?", (topico_id,)).fetchone()[0] or ""
                            if not tudo.strip():
                                avisar("Escreva primeiro o que estudou; a IA analisa a partir disso.", "warning")
                            else:
                                with st.spinner("A IA está analisando o seu bloco..."):
                                    resp = gemini_texto(prompt_analise_bloco(conn, row, orientacao, tudo))
                                conn.execute("UPDATE topicos SET analise_ia = ? WHERE id = ?",
                                             (f"{hoje_local():%d/%m}\n{resp}", topico_id))
                                conn.commit()
                                avisar("Análise da IA pronta: veja no bloco, em ➕ Mais opções.")
                        except Exception as e:
                            avisar(f"A IA não respondeu: {e}.", "error")
                        st.rerun()
                if _anal:
                    _data_a, _, _txt_a = _anal.partition("\n")
                    st.markdown(f"🤖 **Análise da IA ({_data_a})**\n\n{_txt_a}")
                    st.caption("A IA pode errar: use como orientação e confira com o material do curso.")
                _ch, _mod = _gemini_cfg()
                st.caption(f"🔑 Chave do Gemini: **encontrada** (modelo {_mod})." if _ch else
                           "🔑 Chave do Gemini: **não encontrada** nos Secrets do app. A análise da IA só funciona com ela.")

                # 📋 pedido do caderno (nos blocos de revisão ele fica no quadro de revisão direcionada)
                if not e_redacao and not _quadro_rev:
                    st.divider()
                    st.markdown("**📋 Pedido de questões (quiz)**")
                    n_q = st.select_slider("Quantidade de questões", options=[10, 20, 30, 40, 50], value=40,
                                           key=f"cad_n_{topico_id}")
                    _ped = texto_pedido_caderno(row, orientacao, anot, n_q, estudado_txt)
                    botao_copiar(_ped, f"cad_{topico_id}")
                    st.caption("Depois de copiar, abra a conversa com o Claude no projeto CONCURSO CBMPE e cole. "
                               "Ele devolve o caderno em quiz, com correção e comentário a cada questão.")
                    if st.toggle("👀 Ver o texto do pedido", key=f"cad_ver_{topico_id}"):
                        st.text_area("Pedido", value=_ped, height=220, key=f"cad_txt_{topico_id}_{n_q}",
                                     label_visibility="collapsed",
                                     help="Se o botão não copiar, toque e segure no texto, escolha 'Selecionar tudo' e depois 'Copiar'.")

                # ✏️ orientação
                st.divider()
                if st.toggle("✏️ Escrever ou editar a orientação", key=f"ori_tg_{topico_id}"):
                    novo_txt = st.text_area("Orientação", value=orientacao, height=150,
                                            key=f"ori_{topico_id}", label_visibility="collapsed")
                    if st.button("💾 Salvar orientação", key=f"ori_salvar_{topico_id}"):
                        try:
                            salvar_orientacao(conn, row['materia'], row['nome'], novo_txt)
                            ok = buscar_orientacao(conn, row['materia'], row['nome']) == novo_txt.strip()
                            avisar("Orientação salva e conferida." if ok else
                                   "Orientação apagada." if not novo_txt.strip() else
                                   "A orientação não foi confirmada no banco. Tente de novo.",
                                   "success" if ok or not novo_txt.strip() else "error")
                        except Exception as e:
                            avisar(f"Orientação NÃO salva. Erro: {e}", "error")
                        st.rerun()
    return timer_data['status'] == 'RODANDO'


def escolher_objetivo(opcoes, label="Objetivo:", key=None):
    """NOVO (17/11/2026): com um objetivo só, escolhe sozinho (sem caixa de seleção)."""
    opcoes = list(opcoes)
    if len(opcoes) == 1:
        return opcoes[0]
    return st.selectbox(label, opcoes, key=key)

def onde_reorganizar(meta_id):
    """Texto com o botão certo para reorganizar, conforme a escala esteja ligada ou não."""
    return ("o botão '🔁 Reorganizar agora' no topo de 📅 Hoje" if escala_ativa(meta_id)
            else "'🔁 Fiquei para trás' em 🗓️ Cronograma")

def _fmt_h(minutos):
    h, m = divmod(int(minutos), 60)
    return f"{h}h{m:02d}" if m else f"{h}h"

# -----------------------------------------------------------------------------
# NOVO (25/12/2026): 🏃 Treino de hoje (TAF) na tela Hoje — ETAPA 1 da junção com o app do TAF.
# Só LÊ o plano de treino que o app do TAF guarda no GitHub (mesmo arquivo dados_<perfil>.json),
# então os dois apps mostram sempre a mesma coisa. Nada é gravado no arquivo do TAF nesta etapa.
# Secrets do app de estudos:  [taf]  token = "..."  (o GITHUB_TOKEN do app do TAF)
#                                    repo  = "..."  (o DATA_REPO do app do TAF)
# -----------------------------------------------------------------------------
def _taf_cfg():
    try:
        sec = st.secrets.get("taf")
        if sec and sec.get("token") and sec.get("repo"):
            return str(sec["token"]).strip(), str(sec["repo"]).strip()
    except Exception:
        pass
    return None

def _taf_ler(repo, token, perfil):
    return taf_modulo.ler(repo, token, perfil)

def taf_resumo_do_dia(dados, tipo_dia, hoje):
    return taf_modulo.resumo_do_dia(dados, tipo_dia, hoje)

def _ir_para_treino():
    st.session_state["menu_nav"] = "🏃 Treino"

def _taf_perfil_ligado():
    """Perfil do TAF ligado a ESTA conta, só se o PIN do perfil já foi conferido (25/12/2026: proteção pedida na avaliação)."""
    perfil = get_config("taf_perfil", "").strip()
    return perfil if perfil and get_config("taf_perfil_ok", "") == perfil else ""

def tela_ligar_taf(cfg_taf, chave):
    """Ligar o perfil do TAF a esta conta: nome do perfil + PIN do app do TAF (só o dono sabe)."""
    atual = get_config("taf_perfil", "").strip()
    st.caption("Ligue seu plano de treino a esta conta: digite o nome do seu perfil no app do TAF e o seu PIN de lá. "
               "O PIN é pedido uma vez só, para ninguém com outra conta ver ou mexer no seu treino.")
    with st.form(f"taf_ligar_{chave}"):
        nome = st.text_input("Nome do perfil no app do TAF", value=atual)
        pin = st.text_input("PIN do app do TAF", type="password")
        if st.form_submit_button("🔐 Ligar o treino"):
            nome_n = nome.strip().lower()
            dados, _, erro = taf_modulo.ler_agora(cfg_taf[1], cfg_taf[0], nome_n)
            if erro:
                st.error(f"Não consegui ligar: {erro}.")
            elif not taf_base.tem_pin(dados):
                st.error("Esse perfil ainda não tem PIN. Crie um PIN no app do TAF (barra lateral) e tente de novo.")
            elif not taf_base.conferir_pin(pin, dados):
                st.error("PIN incorreto.")
            else:
                set_config("taf_perfil", nome_n)
                set_config("taf_perfil_ok", nome_n)
                st.rerun()

def quadro_treino_hoje(cfg_esc):
    cfg_taf = _taf_cfg()
    if not cfg_taf:
        return  # sem os Secrets do TAF, o quadro não aparece (ex.: contas que não treinam para TAF)
    perfil = _taf_perfil_ligado()
    with st.container(border=True):
        st.markdown("**🏃 Treino de hoje (TAF)**")
        if not perfil:
            with st.expander("🔐 Ligar meu treino do TAF", expanded=bool(get_config("taf_perfil", "").strip())):
                tela_ligar_taf(cfg_taf, "hoje")
            return
        dados, erro = _taf_ler(cfg_taf[1], cfg_taf[0], perfil)
        if erro:
            st.warning(f"Não consegui ler o treino: {erro}.")
        else:
            hoje = hoje_local()
            tipo = tipo_do_dia(cfg_esc, hoje) if cfg_esc.get("ativa") else None
            r = taf_resumo_do_dia(dados, tipo, hoje)
            st.markdown(r["conselho"])
            if r["total"]:
                st.progress(r["feitos"] / r["total"],
                            text=f"Semana {r['semana']} do treino: {r['feitos']} de {r['total']} treinos feitos")
            for t in r["feito_hoje"]:
                st.success(f"✅ Feito hoje: {t.get('dia_nome', 'treino')}")
            p = r["pendente"]
            if p and not r["feito_hoje"] and tipo != "servico":
                st.markdown(f"📌 **Próximo: {p.get('dia_nome', 'treino')}**")
                with st.expander(f"Ver os {len(p.get('exercicios', []))} exercícios"):
                    for i, ex in enumerate(p.get("exercicios", []), 1):
                        st.markdown(f"**{i}. {ex.get('nome', '')}** — `{ex.get('series', 1)}x {ex.get('reps', '')}`")
                        if ex.get("detalhes"):
                            st.caption(ex["detalhes"])
            elif p and tipo == "servico":
                st.caption(f"Próximo treino (para o próximo dia livre): {p.get('dia_nome', '')}")
            elif not p and r["total"]:
                st.info("🎉 Semana de treino concluída. Na página 🏃 Treino, a próxima semana é montada pela IA.")
                st.button("📅 Ir para o Treino", key="taf_ir2", on_click=_ir_para_treino)
            if p and not r["feito_hoje"]:
                st.button("📝 Registrar o treino", key="taf_ir", on_click=_ir_para_treino, type="primary")
        with st.expander("⚙️ Trocar o perfil do TAF"):
            st.caption(f"Perfil ligado: **{perfil}**")
            if st.button("Desligar este perfil", key="taf_perfil_off"):
                set_config("taf_perfil", "")
                set_config("taf_perfil_ok", "")
                st.rerun()


def quadro_revisar_hoje(conn, meta_id, cfg_esc):
    """NOVO (25/12/2026): 📌 Revisar hoje na tela Hoje — a fila de revisão (pontos fracos + rodízio) vira tarefa do dia.
    A lista do dia é montada uma vez e guardada, para não mudar enquanto você marca o que revisou."""
    hoje = hoje_local()
    tipo = tipo_do_dia(cfg_esc, hoje) if cfg_esc.get("ativa") else "livre"
    n = {"livre": 3, "pos": 2, "servico": 1, "folga": 0}.get(tipo, 3)
    if n == 0:
        return
    # NOVO (28/12/2026): um quadro só por dia — se hoje já tem bloco de revisão, vale o 🎯 quadro do bloco
    try:
        _ini = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
        _bl = blocos_do_dia(conn, meta_id, _idx_de_data(_ini, hoje))
        if any(_bloco_de_revisao(r["materia"], topico_sem_prefixo(r["nome"])) for _, r in _bl.iterrows()):
            return
    except Exception:
        pass
    try:
        df = prioridades_revisao(conn, meta_id, hoje)
    except Exception:
        return
    if df is None or df.empty:
        return
    chave = f"revisar_hoje_{meta_id}"
    try:
        salvo = _json_esc.loads(get_config(chave, "{}"))
    except Exception:
        salvo = {}
    if salvo.get("data") != hoje.isoformat() or salvo.get("n") != n:
        recentes = df["dias_rev"].notna() & (df["dias_rev"] < 3)
        fracos = df[(df["n"] > 0) & (df["dominio"] < 0.8) & ~recentes]
        esquecidos = df[(df["dias_rev"].isna() | (df["dias_rev"] >= REV_RODIZIO_DIAS)) & ~recentes]
        itens = [(r["materia"], r["assunto"]) for _, r in fracos.head(max(1, n - 1)).iterrows()]
        for _, r in esquecidos.sort_values("prioridade", ascending=False).iterrows():
            if len(itens) >= n:
                break
            if (r["materia"], r["assunto"]) not in itens:
                itens.append((r["materia"], r["assunto"]))
        for _, r in df[~recentes].iterrows():  # completa, se faltar
            if len(itens) >= n:
                break
            if (r["materia"], r["assunto"]) not in itens:
                itens.append((r["materia"], r["assunto"]))
        salvo = {"data": hoje.isoformat(), "n": n, "itens": itens}
        set_config(chave, _json_esc.dumps(salvo, ensure_ascii=False))
    itens = [tuple(x) for x in salvo.get("itens", [])]
    if not itens:
        return
    feitos = {(m, a) for m, a in conn.execute("SELECT materia, assunto FROM revisao_assuntos WHERE meta_id = ? AND data = ?",
                                               (int(meta_id), hoje.isoformat())).fetchall()}
    linhas = {(r["materia"], r["assunto"]): r for _, r in df.iterrows()}
    catalogo = apostilas_revisao()
    n_ok = sum(1 for it in itens if it in feitos)
    with st.container(border=True):
        st.markdown(f"**📌 Revisar hoje** ({n_ok} de {len(itens)}) — uns 15 min por assunto"
                    + (" · dia de serviço: só se der" if tipo == "servico" else ""))
        for k, (m, a) in enumerate(itens):
            r = linhas.get((m, a))
            ok = (m, a) in feitos
            c1, c2 = st.columns([5, 2])
            with c1:
                st.markdown(("✅ ~~" if ok else "• ") + f"**{m}** – {a}" + ("~~" if ok else ""))
                if r is not None and not ok:
                    lk = _links_material(conn, meta_id, r, catalogo)
                    st.caption(_motivo_assunto(r) + (f"  \n{lk}" if lk else ""))
            with c2:
                if not ok and st.button("✅ Revisei", key=f"revhoje_{meta_id}_{k}"):
                    conn.execute("INSERT INTO revisao_assuntos (meta_id, materia, assunto, data, topico_id, tipo) "
                                 "VALUES (?,?,?,?,?,?)", (int(meta_id), m, a, hoje.isoformat(), None, "hoje"))
                    conn.commit()
                    st.rerun()
        st.caption("Aparece só nos dias sem bloco de revisão. O que você marcar aqui também conta para o quadro dos blocos de revisão. "
                   "Como revisar: leia a 📄 apostila de revisão (ou a 📘 do bloco) e refaça as questões que errou nesse "
                   "assunto. A lista junta seus pontos fracos (simulados e questões; erro com certeza pesa mais) e os "
                   f"assuntos há mais de {REV_RODIZIO_DIAS} dias sem revisão.")


def painel_escala_hoje(conn, meta_id, cfg):
    """Cartão no topo da rotina: tipo de hoje, meta do dia, próximos dias e ajuste de imprevistos."""
    hoje = hoje_local()
    tipo = tipo_do_dia(cfg, hoje)
    meta = minutos_do_dia(cfg, hoje)
    textos = {
        "servico": "Sem blocos obrigatórios hoje. Se o serviço permitir, faça algumas questões ou leia a lei seca "
                   "no celular, e registre aqui. Se não der, tudo bem: o plano já conta com isso.",
        "pos": f"Meta leve de **{_fmt_h(meta)}**. Descanse primeiro; os blocos de hoje são de fixação (revisão, lei seca).",
        "livre": f"Meta de **{_fmt_h(meta)}**. É o dia do conteúdo novo e mais pesado.",
        "folga": "Dia marcado como sem estudo. Descanse sem culpa: o plano já conta com isso."}
    # NOVO (17/11/2026): um painel único no topo, com no máximo 3 avisos (o mais importante primeiro)
    alertas = []   # (prioridade, texto) — menor número = mais importante
    if conn.execute("SELECT 1 FROM metas WHERE id = ? AND nome = ?", (int(meta_id), CRONO_META_NOME)).fetchone():
        vespera = DATA_PROVA_CFO - datetime.timedelta(days=1)
        if tipo_do_dia(cfg, vespera) == "servico" and hoje <= vespera:
            alertas.append((1, f"⚠️ O plantão cai em **{vespera:%d/%m}, véspera da prova**. Peça troca ou dispensa com "
                               "antecedência; se conseguir, marque o dia em 🚨 Mudou algo?"))
    rev_txt, nivel = texto_revisao_final(conn, meta_id)
    if rev_txt and nivel != "ok":
        alertas.append((0 if nivel == "critico" else 2, "📉 " + rev_txt))
    reorganizado = bool(desfazer_disponivel(meta_id))
    n_atr = blocos_atrasados(conn, meta_id, hoje).shape[0]
    if reorganizado:
        alertas.append((3, "🔁 O cronograma foi **reorganizado hoje** (pelo app ou porque você adiou um bloco)."))
    elif n_atr:
        alertas.append((2, f"⏪ {n_atr} bloco(s) de dias anteriores sem concluir. Marque nas abas ⏪ o que estudou e "
                           "toque em 🔁 Reorganizar."))
    _fora = conn.execute("""SELECT t.id, m.nome, t.nome, COALESCE(t.minutos_planejados, 0) FROM topicos t
                            JOIN materias m ON t.materia_id = m.id WHERE m.meta_id = ? AND t.semana IS NULL
                              AND t.status <> 'Concluído' AND t.id IN (%s)""" % (",".join(str(i) for i in nao_couberam_ids(meta_id)) or "0"),
                         (int(meta_id),)).fetchall()
    if _fora:
        alertas.append((1, f"📥 **{len(_fora)} bloco(s) não couberam até a prova** (≈ {sum(x[3] for x in _fora) / 60:.0f} h). "
                           "Estão na lista abaixo; entram sozinhos quando sobrar espaço."))
    alertas.sort(key=lambda x: x[0])
    with st.container(border=True):
        st.markdown(f"**Hoje: {TIPOS_DIA[tipo]}.** {textos[tipo]}")
        _hj = conn.execute("""SELECT COALESCE(SUM(s.minutos), 0), COALESCE(SUM(CASE WHEN s.origem = 'questoes'
                                     THEN s.minutos ELSE 0 END), 0)
                              FROM sessoes s JOIN topicos t ON s.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                              WHERE m.meta_id = ? AND s.data = ?""", (int(meta_id), hoje.isoformat())).fetchone()
        if _hj[0]:
            st.caption(f"⏱️ Estudado hoje: **{_fmt_h(int(_hj[0]))}**" + (f" de {_fmt_h(meta)}" if meta else "")
                       + (f" (inclui {_fmt_h(int(_hj[1]))} de questões fora dos blocos)" if _hj[1] else ""))
        for _, txt_al in alertas[:3]:
            st.markdown(txt_al)
        if len(alertas) > 3:
            st.caption(f"+{len(alertas) - 3} aviso(s) menos urgente(s).")
        if reorganizado:
            if st.button("↩️ Desfazer a reorganização de hoje", key="desf_auto",
                         help="Volta os blocos para as datas de antes. O que você marcou como estudado continua."):
                try:
                    n = desfazer_reorganizacao(conn, meta_id)
                    avisar(f"Desfeito: {n} blocos voltaram para as datas de antes. Marque o que estudou nas abas ⏪ "
                           "e depois toque em 🔁 Reorganizar.")
                except Exception as e:
                    avisar(f"NÃO foi desfeito. Erro: {e}", "error")
                st.rerun()
        elif n_atr:
            if st.button("🔁 Reorganizar agora (depois de marcar o que estudou)", key="reorg_agora"):
                try:
                    _foto_cronograma(conn, meta_id)
                    r = aplicar_pela_escala(conn, meta_id, hoje, cfg, parcial=True)
                    if "erro" in r and "plano" not in r:
                        avisar("🔁 " + r["erro"], "warning")
                    elif r.get("parcial"):
                        avisar(f"Cronograma reorganizado a partir de hoje. {len(r['sobra'])} bloco(s) não couberam até a prova "
                               "e ficaram na lista 📥 Não couberam.", "warning")
                    else:
                        avisar("Cronograma reorganizado a partir de hoje. Retirados para caber: " + resumo_cortes_escala(r) + ".",
                               "success")
                except Exception as e:
                    avisar(f"NÃO foi reorganizado. Erro: {e}", "error")
                st.rerun()
        if rev_txt and nivel == "ok":
            st.caption("📘 " + rev_txt)
    prox = []
    for k in range(1, 5):
        d = hoje + datetime.timedelta(days=k)
        t = tipo_do_dia(cfg, d)
        prox.append(f"{DIAS_ABREV[d.weekday()]} {d:%d/%m} {TIPOS_DIA[t].split()[0]}"
                    + (f" {_fmt_h(minutos_do_dia(cfg, d))}" if minutos_do_dia(cfg, d) else ""))
    st.caption("Próximos dias: " + " · ".join(prox))
    if _fora:
        with st.expander(f"📥 Não couberam no cronograma ({len(_fora)})"):
            st.caption("Não cabem até a prova com a meta atual. Voltam sozinhos para o cronograma quando sobrar espaço "
                       "(ao adiantar blocos, aumentar a meta ou ganhar um dia livre). Se tiver tempo, ponha um hoje.")
            _ini = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
            for _tid, _m, _n, _min in _fora:
                c_a, c_b = st.columns([4, 1])
                c_a.markdown(f"**{_m}** – {topico_sem_prefixo(_n)} · {_min} min")
                if c_b.button("📌 Hoje", key=f"fora_hoje_{_tid}"):
                    _idx = _idx_de_data(_ini, hoje)
                    _sem, _dia = _idx // 7 + 1, _idx % 7
                    _ord = conn.execute("""SELECT COALESCE(MAX(t.ordem), 0) + 1 FROM topicos t JOIN materias m ON t.materia_id = m.id
                                           WHERE m.meta_id = ? AND t.semana = ? AND t.dia = ?""",
                                        (int(meta_id), _sem, _dia)).fetchone()[0]
                    conn.execute("UPDATE topicos SET semana = ?, dia = ?, ordem = ?, nome = ? WHERE id = ?",
                                 (_sem, _dia, _ord, nome_topico_crono(_sem, _dia, topico_sem_prefixo(_n), _ini), _tid))
                    conn.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES (?, ?)",
                                 (f"nao_couberam_{meta_id}", _json_esc.dumps([i for i in nao_couberam_ids(meta_id) if i != _tid])))
                    conn.commit()
                    avisar(f"\"{topico_sem_prefixo(_n)}\" entrou nos blocos de hoje.")
                    st.rerun()
    with st.expander("🚨 Mudou algo? (serviço extra, PJES, prova na faculdade, imprevisto)"):
        st.write("Diga como fica o dia. O app reorganiza o que vem pela frente sozinho, sem apagar nada do que você já fez.")
        c1, c2 = st.columns(2)
        with c1:
            d_esp = st.date_input("Dia", value=hoje, min_value=hoje, format="DD/MM/YYYY", key="esp_data")
        with c2:
            opcoes = list(TIPOS_DIA)
            t_esp = st.selectbox("Como fica esse dia", opcoes, format_func=lambda t: TIPOS_DIA[t],
                                 index=opcoes.index(tipo_do_dia(cfg, d_esp)), key="esp_tipo")
        if st.button("💾 Salvar e reorganizar", key="esp_btn"):
            novo = {**cfg, "especiais": {**cfg.get("especiais", {}), d_esp.isoformat(): t_esp}}
            # dias especiais antigos não servem mais para nada: limpa
            novo["especiais"] = {k: v for k, v in novo["especiais"].items() if k >= hoje.isoformat()}
            r = planejar_pela_escala(conn, meta_id, hoje, novo)
            if "erro" in r and "plano" not in r:
                avisar("NÃO foi salvo: " + r["erro"], "error")
            else:
                gravar_escala(meta_id, novo)
                r = aplicar_pela_escala(conn, meta_id, hoje, novo, parcial=True)
                avisar(f"{d_esp:%d/%m} agora é {TIPOS_DIA[t_esp]}. Cronograma reorganizado a partir de hoje. "
                       f"Retirados para caber: {resumo_cortes_escala(r)}.")
            st.rerun()

def tela_config_escala(conn, meta_id):
    """Configuração da escala (aparece em 🗓️ Cronograma)."""
    cfg = ler_escala(meta_id)
    hoje = hoje_local()
    titulo = ("🚓 Minha escala de serviço: " + ("LIGADA" if cfg["ativa"] else "desligada"))
    with st.expander(titulo, expanded=not cfg["ativa"]):
        st.write("O app distribui o cronograma pelos seus dias de verdade (inclusive sábado e domingo), conforme a escala. "
                 "Cada tipo de dia tem a sua meta. Assim o plano cabe na sua rotina e você não precisa redimensionar toda semana.")
        nomes_esc = list(ESCALAS)
        ciclo_atual = next((n for n in nomes_esc if ESCALAS[n] == int(cfg.get("ciclo", 4))), "24×72")
        c1, c2 = st.columns(2)
        with c1:
            nome_esc = st.selectbox("Escala", nomes_esc, index=nomes_esc.index(ciclo_atual), key="cfg_esc_tipo")
        with c2:
            ref_padrao = datetime.date.fromisoformat(cfg["ref_servico"]) if cfg.get("ref_servico") else hoje
            ref = st.date_input("Data de um dia de serviço (o próximo ou o último)", value=ref_padrao, format="DD/MM/YYYY",
                                key="cfg_esc_ref")
        fim_padrao = datetime.date.fromisoformat(cfg["fim"]) if cfg.get("fim") else (ultima_data_cronograma(conn, meta_id) or hoje)
        fim_esc = st.date_input("Último dia de estudo do cronograma", value=fim_padrao, min_value=hoje,
                                format="DD/MM/YYYY", key="cfg_esc_fim")
        st.markdown("**Meta de estudo por tipo de dia** (em horas)")
        m1, m2, m3 = st.columns(3)
        with m1:
            h_serv = st.number_input("🚓 Serviço", 0.0, 4.0, cfg["min"]["servico"] / 60, 0.25, key="cfg_esc_serv",
                                     help="Recomendado: 0. Questões no celular, se der, são bônus.")
        with m2:
            h_pos = st.number_input("😴 Pós-serviço", 0.0, 6.0, cfg["min"]["pos"] / 60, 0.25, key="cfg_esc_pos")
        with m3:
            h_livre = st.number_input("📚 Dia livre", 0.5, 10.0, cfg["min"]["livre"] / 60, 0.25, key="cfg_esc_livre")
        auto = st.checkbox("Reorganizar sozinho, todo dia, o que ficar pendente (sem precisar apertar botão)",
                           value=bool(cfg.get("auto", True)), key="cfg_esc_auto")
        novo = {**cfg, "ativa": True, "ciclo": ESCALAS[nome_esc], "ref_servico": ref.isoformat(), "auto": auto,
                "desde": (cfg.get("desde") if cfg["ativa"] and cfg.get("desde") else hoje.isoformat()),
                "fim": fim_esc.isoformat(),
                "min": {"servico": int(round(h_serv * 60)), "pos": int(round(h_pos * 60)), "livre": int(round(h_livre * 60))}}
        prox = []
        for k in range(0, 8):
            d = hoje + datetime.timedelta(days=k)
            prox.append(f"{DIAS_ABREV[d.weekday()]} {d:%d/%m} {TIPOS_DIA[tipo_do_dia(novo, d)].split()[0]}")
        st.caption("Como ficam os próximos dias: " + " · ".join(prox))
        semana_min = sum(minutos_do_dia(novo, hoje + datetime.timedelta(days=k)) for k in range(28)) / 4
        plano = planejar_pela_escala(conn, meta_id, hoje, novo)
        if "erro" in plano and "plano" not in plano:
            st.error(plano["erro"])
        else:
            k1, k2, k3 = st.columns(3)
            k1.metric("Média por semana", _fmt_h(semana_min))
            k2.metric("Tempo disponível até o fim", f"{plano['capacidade'] / 60:.0f} h")
            k3.metric("Tempo que falta estudar", f"{plano['necessario'] / 60:.0f} h")
            if "erro" in plano:
                st.error(plano["erro"])
            elif plano["cortes"]:
                st.warning(f"Para caber até {plano['fim']:%d/%m/%Y}, sairiam: {resumo_cortes_escala(plano)}. "
                           "Conteúdo novo, simulados e lei seca nunca são cortados. "
                           "Se quiser manter tudo, aumente um pouco a meta dos dias livres.")
            else:
                st.success(f"Cabe tudo até {plano['fim']:%d/%m/%Y}, sem cortar nada.")
        if st.button("💾 Salvar escala e reorganizar a partir de hoje", type="primary", key="cfg_esc_btn",
                     disabled=("erro" in plano and "plano" not in plano)):
            try:
                gravar_escala(meta_id, novo)
                r = aplicar_pela_escala(conn, meta_id, hoje, novo, parcial=True)
                set_config(f"escala_auto_{meta_id}", hoje.isoformat() + "p")
                avisar(f"Escala salva e cronograma reorganizado: {len(r['plano'])} blocos distribuídos de hoje até "
                       f"{r['fim']:%d/%m/%Y}. Retirados para caber: {resumo_cortes_escala(r)}.")
            except Exception as e:
                avisar(f"NÃO foi salvo. Erro: {e}", "error")
            st.rerun()
        if cfg["ativa"] and st.button("Desligar a escala (voltar ao modo segunda a sexta)", key="cfg_esc_off"):
            gravar_escala(meta_id, {**cfg, "ativa": False})
            avisar("Escala desligada. Os blocos continuam nos dias em que estão; use '🔁 Fiquei para trás' se precisar.", "info")
            st.rerun()

# NOVO (17/11/2026): menu enxuto (7 itens). Simulados e Desempenho ganharam abas; Planejar foi para o Gerenciador.
menu = st.sidebar.radio("Navegação", [
    "📅 Hoje",
    "🗓️ Cronograma",
    "📝 Questões",
    "🏁 Simulados",
    "✍️ Redações",
    "📊 Desempenho",
    "📚 Já estudados",
    *(["🏃 Treino"] if _taf_cfg() else []),
    "⚙️ Gerenciador"
], key="menu_nav")
if _usuario():
    with st.sidebar:
        st.markdown("---")
        st.markdown(f"👤 **{_usuario()['nome']}**" + (" · dono do app" if _usuario()['admin'] else ""))
        with st.expander("🔐 Trocar minha senha"):
            with st.form("form_trocar_senha", clear_on_submit=True):
                s_atual = st.text_input("Senha atual", type="password")
                s_nova = st.text_input("Nova senha (mínimo 6)", type="password")
                s_nova2 = st.text_input("Repita a nova senha", type="password")
                if st.form_submit_button("Trocar senha"):
                    if s_nova != s_nova2:
                        st.error("As duas senhas novas não são iguais.")
                    else:
                        try:
                            r = _rpc("trocar_senha", {"p_sessao": _usuario()["sessao"], "p_atual": s_atual, "p_nova": s_nova})
                            (st.success if r and r.get("ok") else st.error)((r or {}).get("mensagem", "Erro."))
                        except Exception as e:
                            st.error(f"Não foi possível trocar a senha agora. Detalhe: {str(e)[:120]}")
        if st.button("🚪 Sair"):
            try:
                _rpc("sair", {"p_sessao": _usuario()["sessao"]})
            except Exception:
                pass
            st.session_state.pop("usuario", None)
            st.rerun()
mostrar_avisos()
_ne = nuvem_estado()
if _ne["status"] == "erro":
    st.error("☁️ O app NÃO conseguiu ler seus dados da nuvem ao abrir. Para não perder nada, ele NÃO vai gravar "
             f"na nuvem agora. Toque em \"Tentar de novo\" em 1 minuto; se continuar, me avise. Detalhe: {_ne['erro'][:150]}")
    if st.button("🔄 Tentar ler a nuvem de novo"):
        _nuvem_estado_da_sessao.clear()
        _ne2 = nuvem_estado()
        avisar({"ok": "Nuvem lida com sucesso: seus dados foram carregados.",
                "vazia": "Nuvem conectada (ainda sem cópias guardadas)."}.get(_ne2["status"], "") if _ne2["status"] in ("ok", "vazia")
               else "Ainda não foi possível ler a nuvem.", "info" if _ne2["status"] in ("ok", "vazia") else "error")
        st.rerun()
elif not _ne["ativa"]:
    st.warning("☁️ A guarda na nuvem ainda não está configurada: seus dados podem sumir quando o app reiniciar. "
               "Baixe o backup em ⚙️ Gerenciador → 📅 Cronogramas.")


def ajuste_estatuto_14_10(conn):
    """Ajuste pedido em 14/10/2026: o Estatuto (Lei 6.783), prioridade do edital, passa para hoje.
    Troca os blocos 1 e 3 de segunda (12/10) com os de quarta (14/10) da semana 1. Roda uma vez só,
    apenas em 14/10, e só se os quatro blocos ainda estiverem pendentes (nada do seu progresso se perde)."""
    chave = "ajuste_estatuto_2026_10_14"
    if get_config(chave, "") or hoje_local() != datetime.date(2026, 10, 14):
        return
    c = conn.cursor()
    c.execute("SELECT id FROM metas WHERE nome = ?", (CRONO_META_NOME,))
    meta = c.fetchone()
    if not meta:
        return
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta[0]}", CRONO_INICIO.isoformat()))
    if inicio != CRONO_INICIO:
        return
    blocos = {}
    for dia, ordem in ((0, 1), (0, 3), (2, 1), (2, 3)):
        c.execute("""SELECT t.id, t.nome, t.status, COALESCE(t.minutos_estudados, 0) FROM topicos t
                     JOIN materias m ON t.materia_id = m.id
                     WHERE m.meta_id = ? AND t.semana = 1 AND t.dia = ? AND t.ordem = ?""", (meta[0], dia, ordem))
        r = c.fetchone()
        if not r or r[2] != "Pendente" or r[3] > 0:
            set_config(chave, "pulado")
            return
        blocos[(dia, ordem)] = r
    if "Estatuto" not in blocos[(0, 1)][1]:
        set_config(chave, "pulado")
        return
    for ordem in (1, 3):
        seg, qua = blocos[(0, ordem)], blocos[(2, ordem)]
        for tid, nome, novo_dia in ((seg[0], seg[1], 2), (qua[0], qua[1], 0)):
            c.execute("UPDATE topicos SET dia = ?, nome = ? WHERE id = ?",
                      (novo_dia, nome_topico_crono(1, novo_dia, topico_sem_prefixo(nome), inicio), tid))
    conn.commit()
    set_config(chave, "feito")

def preencher_sessoes_antigas(conn):
    """Uma vez só: minutos registrados antes da tabela de sessões viram sessões na data do bloco (estimativa)."""
    if get_config("sessoes_preenchidas", ""):
        return
    linhas = conn.execute("""SELECT t.id, t.semana, t.dia, t.minutos_estudados, m.meta_id FROM topicos t
                             JOIN materias m ON t.materia_id = m.id
                             WHERE COALESCE(t.minutos_estudados, 0) > 0 AND t.semana IS NOT NULL
                               AND t.id NOT IN (SELECT topico_id FROM sessoes)""").fetchall()
    for tid, sem, dia, mins, meta_id in linhas:
        inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
        data = min(inicio + datetime.timedelta(weeks=int(sem) - 1, days=int(dia)), hoje_local())
        conn.execute("INSERT INTO sessoes (data, topico_id, minutos, origem) VALUES (?, ?, ?, 'estimado')",
                     (data.isoformat(), tid, int(mins)))
    conn.commit()
    set_config("sessoes_preenchidas", "sim")

def ajuste_progresso_2026_11_01(conn):
    """Pedido em 01/11/2026: registrar o que já foi estudado e ligar a escala 24×72 (serviço em 03/11/2026).
    - Código Disciplinar: estudado por inteiro (falta revisar) → blocos de conteúdo concluídos; lei seca fica para revisão.
    - Estatuto: parou no art. 18 → próximo bloco do Estatuto fica 'Parcial' com a anotação.
    - Direito Administrativo: noções iniciais em andamento → anotação no bloco.
    Roda uma vez só, só na conta do dono e só depois de ler a nuvem."""
    chave = "ajuste_progresso_2026_11_01"
    est = nuvem_estado()
    if get_config(chave, "") or (est["ativa"] and est["status"] != "ok"):
        return
    if _usuario() and not _usuario().get("admin"):
        set_config(chave, "pulado (não é o dono)")
        return
    meta = conn.execute("SELECT id FROM metas WHERE nome = ?", (CRONO_META_NOME,)).fetchone()
    if not meta:
        set_config(chave, "pulado (sem cronograma CFO)")
        return
    mid = meta[0]
    linhas = conn.execute("""SELECT t.id, t.nome, t.status FROM topicos t JOIN materias m ON t.materia_id = m.id
                             WHERE m.meta_id = ? AND t.semana IS NOT NULL ORDER BY t.semana, t.dia, t.ordem""", (mid,)).fetchall()
    n_cod = 0
    for tid, nome, status in linhas:
        top = topico_sem_prefixo(nome)
        if "Cód. Disciplinar" in top and not top.startswith("Lei seca:") and "2ª passada" not in top and status != "Concluído":
            salvar_status_topico(conn, tid, "Concluído")
            n_cod += 1
    for tid, nome, status in linhas:
        top = topico_sem_prefixo(nome)
        if top.startswith("Estatuto") and status != "Concluído":
            conn.execute("UPDATE topicos SET status = CASE WHEN status = 'Pendente' THEN 'Parcial' ELSE status END, "
                         "teoria = 1, anotacao = ? WHERE id = ?",
                         ("Você parou no art. 18 do Estatuto (Lei 6.783): continue a partir do art. 19.", tid))
            break
    for tid, nome, status in linhas:
        if topico_sem_prefixo(nome).startswith("Estado, governo e administração") and status != "Concluído":
            conn.execute("UPDATE topicos SET status = CASE WHEN status = 'Pendente' THEN 'Parcial' ELSE status END, "
                         "teoria = 1, anotacao = ? WHERE id = ?",
                         ("Noções iniciais em andamento (Estado, governo, conceito de Direito Administrativo): "
                          "continue daí e siga para as fontes.", tid))
            break
    conn.commit()
    hoje = hoje_local()
    cfg = ler_escala(mid)
    if not cfg["ativa"]:
        cfg = {**cfg, "ativa": True, "ciclo": 4, "ref_servico": "2026-11-03", "auto": True, "desde": hoje.isoformat(),
               "fim": "2027-02-26",  # sexta antes da prova (domingo, 28/02/2027)
               "min": {"servico": 0, "pos": 90, "livre": 300}}
        gravar_escala(mid, cfg)
    r = aplicar_pela_escala(conn, mid, max(hoje, datetime.date(2026, 11, 2)), cfg)
    set_config(f"escala_auto_{mid}", hoje.isoformat() + "p")
    if "erro" in r:
        set_config(chave, "feito com aviso: " + r["erro"])
        avisar("Progresso registrado e escala 24×72 ligada, mas: " + r["erro"], "warning")
        return
    set_config(chave, f"feito em {hoje:%d/%m/%Y}")
    avisar(f"✅ Progresso registrado: {n_cod} blocos do Código Disciplinar concluídos (a lei seca ficou para a revisão), "
           f"Estatuto marcado a partir do art. 19 e Direito Administrativo em andamento. 🚓 Escala 24×72 ligada "
           f"(serviço em 03/11): o cronograma foi distribuído pelos seus dias reais até {r['fim']:%d/%m/%Y}. "
           f"Retirados para caber: {resumo_cortes_escala(r)}.", "info")

conn = get_db()
preencher_sessoes_antigas(conn)
if nuvem_estado()['status'] == 'vazia':
    nuvem_enviar()
ajuste_estatuto_14_10(conn)
recomeco_automatico_20_10(conn)
ajuste_titulos_2026_10_22(conn)
ajuste_progresso_2026_11_01(conn)
ajuste_titulos_2026_11_21(conn)
try:
    ajuste_quimica_2026_11_24(conn)
except Exception as _e_qui:
    avisar(f"Não foi possível reorganizar os blocos de Química agora ({_e_qui}). O app segue funcionando.", "warning")
for (_mid_esc,) in conn.execute("SELECT id FROM metas WHERE ativa = 1").fetchall():
    reorganizar_automatico(conn, _mid_esc)
mostrar_avisos()  # mostra já os avisos dos ajustes automáticos acima
sincronizar_se_mudou()

# =============================================================================
# MENU 1: META & ROTINA DO DIA
# =============================================================================
def _pg_hoje():
    st.header("📅 Hoje")
    
    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    
    if df_metas.empty:
        st.warning("Nenhum objetivo cadastrado. Carregue o cronograma em ⚙️ Gerenciador → 📅 Cronogramas.")
    else:
        meta_sel_rotina = escolher_objetivo(df_metas['nome'].tolist(), "Objetivo:", "obj_hoje")
        meta_id_rotina = df_metas[df_metas['nome'] == meta_sel_rotina]['id'].values[0]

        # NOVO (24/11/2026): barra do avanço no edital, sempre visível na tela Hoje
        if meta_sel_rotina == CRONO_META_NOME:
            try:
                _l_ed, _r_ed, _av_ed, _es_ed = avanco_edital_meta(conn, int(meta_id_rotina))
                _txt_ed = f"📖 Edital estudado: {_pct1(_av_ed)}"
                if _es_ed is not None:
                    _dif = (_av_ed - _es_ed) * 100
                    _txt_ed += f" · previsto até hoje: {_es_ed:.0%} ({_dif:+.0f} pontos)"
                st.progress(min(1.0, _av_ed), text=_txt_ed)
                st.caption("Por matéria: " + " · ".join(f"{m.replace('Legislação dos Militares de PE', 'Legislação')} {v[0]:.0%}"
                                                        for m, v in _r_ed.items())
                           + ". Detalhes em 📊 Desempenho → 📖 Avanço no edital.")
            except Exception:
                pass

        # NOVO: se o objetivo tem cronograma, mostra os blocos de hoje
        if meta_tem_cronograma(meta_id_rotina, conn):
            semana_hoje, dia_hoje = semana_e_dia_de_hoje(meta_id_rotina)
            n_semanas = total_semanas(meta_id_rotina, conn)
            inicio_rot = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id_rotina}", CRONO_INICIO.isoformat()))
            if semana_hoje < 1:
                st.info(f"📆 O cronograma começa na segunda-feira, {inicio_rot:%d/%m/%Y}.")
            elif semana_hoje > n_semanas:
                st.success(f"🏁 O cronograma de {n_semanas} semanas terminou. Boa prova!")
            elif dia_hoje > 4 and not escala_ativa(meta_id_rotina):
                st.info(f"📆 Hoje é fim de semana (semana {semana_hoje}). Use o tempo livre para repor o que ficou pendente:")
                _idx_seg = _idx_de_data(inicio_rot, hoje_local())
                abas_por_dia(conn, meta_id_rotina, inicio_rot, _idx_seg, hoje_local(), None, dias_frente=1)
                # (o relógio agora conta sozinho no aparelho; não precisa recarregar a página a cada segundo)
            else:
                idx_hoje = (semana_hoje - 1) * 7 + dia_hoje
                hoje_iso = hoje_local().isoformat()
                escalas = ler_escalas(meta_id_rotina)
                cfg_esc_rot = ler_escala(meta_id_rotina)
                if cfg_esc_rot["ativa"]:
                    painel_escala_hoje(conn, meta_id_rotina, cfg_esc_rot)
                    quadro_treino_hoje(cfg_esc_rot)  # NOVO (25/12/2026): treino do TAF
                    quadro_revisar_hoje(conn, meta_id_rotina, cfg_esc_rot)  # NOVO (25/12/2026): fila de revisão do dia
                elif hoje_iso in escalas:
                    st.warning("🚨 **Hoje está marcado como dia de escala.** Todo o cronograma foi adiado 1 dia útil: "
                               "o que era de hoje passou para amanhã, o de amanhã para depois, e assim por diante.")
                    if st.button("↩️ Desfazer: não estou mais escalado hoje", key="esc_desfazer"):
                        try:
                            n = deslocar_cronograma(conn, meta_id_rotina, idx_hoje + 1, -1)
                            gravar_escalas(meta_id_rotina, [d for d in escalas if d != hoje_iso])
                            fim = ultima_data_cronograma(conn, meta_id_rotina)
                            avisar(f"Escala desfeita: {n} blocos voltaram 1 dia e os blocos de hoje estão de volta. "
                                   f"O cronograma agora termina em {fim:%d/%m/%Y}.")
                        except Exception as e:
                            avisar(f"NÃO foi desfeito. Erro: {e}", "error")
                        st.rerun()
                else:
                    with st.expander("🚨 Estou escalado hoje (adiar o cronograma 1 dia)"):
                        st.write("Todo o cronograma anda 1 dia útil para frente, a partir de hoje: o que era de hoje vai "
                                 "para amanhã, o de amanhã para depois de amanhã, e assim por diante. Nada é apagado. "
                                 "Sexta-feira passa para a segunda seguinte. O que você já estudou em dias anteriores não muda.")
                        confirma = st.checkbox("Confirmo que estou escalado hoje", key="esc_conf")
                        if st.button("Adiar o cronograma 1 dia", disabled=not confirma, key="esc_btn"):
                            try:
                                n = deslocar_cronograma(conn, meta_id_rotina, idx_hoje, 1)
                                gravar_escalas(meta_id_rotina, escalas + [hoje_iso])
                                restam = conn.execute("""SELECT COUNT(*) FROM topicos t JOIN materias m ON t.materia_id = m.id
                                    WHERE m.meta_id = ? AND (t.semana - 1) * 7 + t.dia = ?""", (int(meta_id_rotina), idx_hoje)).fetchone()[0]
                                fim = ultima_data_cronograma(conn, meta_id_rotina)
                                if restam == 0:
                                    msg = (f"Cronograma adiado 1 dia e conferido: {n} blocos foram para frente. "
                                           f"O último bloco agora é em {fim:%d/%m/%Y}.")
                                    if meta_sel_rotina == CRONO_META_NOME and fim >= datetime.date(2027, 2, 27):
                                        msg += " Atenção: o fim do cronograma encostou na prova (28/02/2027). Me peça para reorganizar as semanas finais."
                                    avisar(msg)
                                else:
                                    avisar("O app tentou adiar, mas ainda há blocos hoje. Tente de novo.", "error")
                            except Exception as e:
                                avisar(f"NÃO foi adiado. Erro: {e}", "error")
                            st.rerun()
                def _conteudo_hoje():
                    st.subheader(f"📆 Semana {semana_hoje} · {DIAS_SEMANA[dia_hoje]} – blocos de hoje")
                    df_hoje = blocos_do_dia(conn, meta_id_rotina, idx_hoje)
                    if df_hoje.empty:
                        if cfg_esc_rot["ativa"]:
                            st.info({"servico": "Hoje é dia de serviço: sem blocos. Bom serviço! Os próximos estão nas abas ⏩.",
                                     "folga": "Hoje está marcado como dia sem estudo. Descanse."}.get(
                                        tipo_do_dia(cfg_esc_rot, hoje_local()), "Nenhum bloco previsto para hoje."))
                        else:
                            st.info("Nenhum bloco previsto para hoje." if hoje_iso not in escalas else
                                    "Hoje é dia de escala: sem blocos. Bom serviço!")
                    r = False
                    for _, row in df_hoje.iterrows():
                        r = cartao_bloco(conn, row, meta_id_rotina) or r
                    return r
                abas_por_dia(conn, meta_id_rotina, inicio_rot, idx_hoje, hoje_local(), _conteudo_hoje)
                # (o relógio agora conta sozinho no aparelho; não precisa recarregar a página a cada segundo)
            sincronizar_se_mudou()
            conn.close()
            st.stop()

        st.info("Este objetivo ainda não tem cronograma. Gere em ⚙️ Gerenciador → 🧭 Planejar concurso novo ou importe em ⚙️ Gerenciador → 📅 Cronogramas.")

# =============================================================================
# MENU 2: CHECKLIST & ACOMPANHAMENTO
# =============================================================================
def _pg_planejar():
    import json as _json
    st.subheader("🧭 Planejar um concurso novo")
    st.write("Marque o quanto você já sabe de cada matéria e a prioridade dela. "
             "O app distribui as horas até a véspera da prova e monta o cronograma.")
    df_ed = pd.read_sql_query("SELECT id, nome, conteudo, ajustes FROM editais ORDER BY id DESC", conn)
    if df_ed.empty:
        tem_cfo = conn.execute("SELECT 1 FROM metas WHERE nome = ?", (CRONO_META_NOME,)).fetchone()
        if tem_cfo:
            st.success("✅ Seu cronograma do CFO CBMPE já está montado e em andamento. Acompanhe em "
                       "'📅 Hoje' e '🗓️ Cronograma'. Se atrasar, o app reorganiza sozinho (escala ligada) ou "
                       "use '🔁 Fiquei para trás' em '🗓️ Cronograma'.")
            st.info("ℹ️ Esta tela serve só para montar o cronograma de um **concurso novo**. Para isso, peça ao "
                    "Claude o arquivo do edital e envie em '⚙️ Gerenciador' → aba '📅 Cronogramas' → '📤 Importar'.")
        else:
            st.info("Nenhum edital salvo ainda. Peça ao Claude o arquivo do edital e envie em "
                    "'⚙️ Gerenciador' → aba '📅 Cronogramas' → '📤 Importar'.")
    else:
        nome_ed = st.selectbox("Edital:", df_ed["nome"].tolist())
        linha_ed = df_ed[df_ed["nome"] == nome_ed].iloc[0]
        edital = _json.loads(linha_ed["conteudo"])
        ajustes = _json.loads(linha_ed["ajustes"] or "{}")
        data_prova_ed = datetime.date.fromisoformat(edital["data_prova"])
        cfg = ajustes.get("_config", {})
        
        st.subheader("1. Sua rotina")
        r1, r2 = st.columns(2)
        hoje = hoje_local()
        proxima_segunda = hoje + datetime.timedelta(days=(7 - hoje.weekday()) % 7)
        with r1:
            inicio_escolhido = st.date_input("Começar a estudar em:", value=datetime.date.fromisoformat(cfg.get("inicio", proxima_segunda.isoformat())),
                                             format="DD/MM/YYYY")
            horas_plan = st.number_input("Horas de estudo por dia (segunda a sexta):", min_value=1.0, max_value=10.0,
                                         value=float(cfg.get("horas", get_config("horas_estudo_dia", "4.0"))), step=0.5)
        with r2:
            pct_rev = st.slider("Semanas finais só de revisão (% do período):", 0, 30, int(cfg.get("pct_revisao", 15)), step=5)
            com_sim = st.checkbox("Incluir simulados nas semanas de revisão", value=bool(cfg.get("simulados", True)))
        st.caption(f"Prova em {data_prova_ed:%d/%m/%Y}. O cronograma vai até a véspera.")
        
        st.subheader("2. Suas matérias")
        st.caption("Conhecimento: 0 = não sei nada · 1 = muito pouco · 2 = pouco · 3 = razoável · 4 = bom · "
                   "5 = bom conhecimento e facilidade de aprender")
        with st.form("form_planejar"):
            novos = {}
            for i, m in enumerate(edital["materias"]):
                aj = ajustes.get(m["nome"], {})
                info = f"{m['pontos']:g} pts" + (f" · {m['bloco']}" if m.get("bloco") else "")
                if m.get("tipo") == "redacao":
                    st.markdown(f"**{m['nome']}** · {info}  \n<small>1 redação por semana, sempre no último dia útil.</small>",
                                unsafe_allow_html=True)
                    st.divider()
                    continue
                st.markdown(f"**{m['nome']}** · {info}")
                c_conh, c_prio = st.columns([3, 1])
                with c_conh:
                    conh = st.radio("Conhecimento", [0, 1, 2, 3, 4, 5], horizontal=True,
                                    index=int(aj.get("conhecimento", m.get("conhecimento", 3))),
                                    key=f"conh_{linha_ed['id']}_{i}", label_visibility="collapsed")
                with c_prio:
                    opcoes_prio = ["Alta", "Média", "Baixa"]
                    prio = st.selectbox("Prioridade", opcoes_prio,
                                        index=opcoes_prio.index(aj.get("prioridade", m["prioridade"])),
                                        key=f"prio_{linha_ed['id']}_{i}", label_visibility="collapsed")
                novos[m["nome"]] = {"conhecimento": int(conh), "prioridade": prio}
                st.divider()
            calcular = st.form_submit_button("📊 Calcular distribuição do tempo", type="primary")
        if calcular:
            novos["_config"] = {"inicio": inicio_escolhido.isoformat(), "horas": horas_plan,
                                "pct_revisao": pct_rev, "simulados": com_sim}
            conn.execute("UPDATE editais SET ajustes = ? WHERE id = ?",
                         (_json.dumps(novos, ensure_ascii=False), int(linha_ed["id"])))
            conn.commit()
            ajustes = novos
            st.session_state[f"calculado_{linha_ed['id']}"] = True
        
        with st.expander("Como o app calcula o tempo"):
            st.markdown("Peso de cada matéria = **pontos no edital × prioridade × conhecimento**.\n\n"
                        "- Prioridade: Alta ×1,5 · Média ×1,0 · Baixa ×0,65\n"
                        "- Conhecimento: 0 ×1,6 · 1 ×1,45 · 2 ×1,3 · 3 ×1,15 · 4 ×1,0 · 5 ×0,85\n\n"
                        "Todo dia tem 30 min de revisão (caderno de erros). A redação ocupa 90 min no último dia útil "
                        "de cada semana. As horas restantes são repartidas pelo peso, alternando as matérias. "
                        "Os tópicos de prioridade Alta recebem mais sessões.")
        
        if st.session_state.get(f"calculado_{linha_ed['id']}") or any(k != "_config" for k in ajustes):
            inicio_seg = inicio_escolhido - datetime.timedelta(days=inicio_escolhido.weekday())
            itens_plan = gerar_cronograma_do_edital(edital, ajustes, inicio_seg, horas_plan, pct_rev / 100, com_sim,
                                                    primeiro_dia=inicio_escolhido)
            if not itens_plan:
                st.error("Não há dias úteis entre a data de início e a prova. Ajuste a data de início.")
            else:
                st.subheader("3. Distribuição calculada")
                df_pl = pd.DataFrame(itens_plan, columns=["Semana", "Dia", "Ordem", "Bloco", "Minutos", "Matéria", "Tópico"])
                tot_h = df_pl["Minutos"].sum() / 60
                k1, k2, k3 = st.columns(3)
                k1.metric("Semanas", int(df_pl["Semana"].max()))
                k2.metric("Horas no total", f"{tot_h:.0f} h")
                k3.metric("Blocos", len(df_pl))
                por_mat = (df_pl.groupby("Matéria")["Minutos"].sum() / 60).round(1).sort_values(ascending=False).reset_index()
                por_mat.columns = ["Matéria", "Horas"]
                por_mat["Parte do tempo"] = por_mat["Horas"] / tot_h
                st.dataframe(por_mat, column_config={
                    "Horas": st.column_config.NumberColumn("Horas", format="%.1f"),
                    "Parte do tempo": st.column_config.ProgressColumn("Parte do tempo", min_value=0.0, max_value=float(por_mat["Parte do tempo"].max()))
                }, use_container_width=True, hide_index=True)
                with st.expander("Ver a semana 1"):
                    df_v = df_pl[df_pl["Semana"] == 1].copy()
                    df_v["Dia"] = df_v["Dia"].apply(lambda d: DIAS_SEMANA[int(d)])
                    st.dataframe(df_v[["Dia", "Bloco", "Minutos", "Matéria", "Tópico"]], use_container_width=True, hide_index=True)
                
                st.subheader("4. Gerar o cronograma")
                c = conn.cursor()
                c.execute("SELECT id FROM metas WHERE nome = ?", (edital["objetivo"],))
                existe_meta = c.fetchone() is not None
                liberado = True
                if existe_meta:
                    st.warning(f"Já existe um cronograma '{edital['objetivo']}'. Gerar de novo APAGA o progresso "
                               "e as questões registradas nele. Baixe um backup antes, se quiser guardar.")
                    liberado = st.checkbox("Entendi. Quero substituir pelo novo cronograma.", key=f"subst_plan_{linha_ed['id']}")
                if st.button("🚀 Gerar e salvar cronograma", type="primary", disabled=not liberado):
                    n = carregar_cronograma(conn, edital["objetivo"], inicio_seg, itens_plan, edital.get("tipo", "Concurso"),
                                            substituir=existe_meta)
                    set_config("horas_estudo_dia", horas_plan)
                    avisar(f"Cronograma gerado: {n} blocos. Veja em '🗓️ Cronograma' e em '📅 Hoje'.")
                    st.rerun()
        else:
            st.info("Marque suas matérias e toque em **📊 Calcular distribuição do tempo**.")

def _pg_cronograma():
    st.header("🗓️ Cronograma")

    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    metas_crono = [r for _, r in df_metas.iterrows() if meta_tem_cronograma(r['id'], conn)]

    if not metas_crono:
        st.info("Nenhum cronograma carregado ainda. Vá em '⚙️ Gerenciador' → aba '📅 Cronogramas' e carregue ou importe um cronograma.")
    else:
        nomes_crono = [r['nome'] for r in metas_crono]
        meta_sel_cr = escolher_objetivo(nomes_crono, "Objetivo:", "obj_crono")
        meta_id_cr = int([r['id'] for r in metas_crono if r['nome'] == meta_sel_cr][0])

        semana_hoje, _ = semana_e_dia_de_hoje(meta_id_cr)
        n_semanas_cr = max(total_semanas(meta_id_cr, conn), 1)
        semana_padrao = min(max(semana_hoje, 1), n_semanas_cr)
        inicio_cr = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id_cr}", CRONO_INICIO.isoformat()))

        tela_config_escala(conn, meta_id_cr)
        if not escala_ativa(meta_id_cr):
          with st.expander("🔁 Fiquei para trás: recomeçar o cronograma a partir de hoje"):
            st.write("O que você já concluiu fica onde está. Tudo o que está pendente (inclusive o atrasado) é "
                     "reorganizado em ordem a partir de hoje, **sem passar da data final**. Para caber, sobras de dias "
                     "atrasados são juntadas (até 4 h por dia) e, se ainda faltar espaço, saem os dias de **revisão geral** "
                     "mais antigos da reta final. Conteúdo novo, simulados e a última semana nunca são cortados.")
            plano_prev = planejar_recomeco(conn, meta_id_cr, hoje_local())
            if "erro" in plano_prev:
                st.error(plano_prev["erro"])
            else:
                st.caption(f"Prévia: {plano_prev['juntadas']} junção(ões) de dias atrasados · "
                           f"{len(plano_prev['cortados_dias'])} dia(s) de revisão geral retirados.")
                if st.checkbox("Confirmo que quero recomeçar a partir de hoje", key="recomeco_conf"):
                    if st.button("🔁 Recomeçar agora", key="recomeco_btn"):
                        try:
                            r = aplicar_recomeco(conn, meta_id_cr, hoje_local())
                            avisar("Cronograma recomeçado a partir de hoje. Retirados para caber: "
                                   + ("; ".join(r.get("resumo_cortes", [])) or "nada") + ".")
                        except Exception as e:
                            avisar(f"NÃO foi recomeçado. Erro: {e}", "error")
                        st.rerun()

        def rotulo_semana(s):
            ini = inicio_cr + datetime.timedelta(weeks=s - 1)
            fim = ini + datetime.timedelta(days=6)
            return f"Semana {s} ({ini:%d/%m} a {fim:%d/%m})" + ("  ← atual" if s == semana_hoje else "")

        semana_sel = st.selectbox("Semana:", list(range(1, n_semanas_cr + 1)), index=semana_padrao - 1, format_func=rotulo_semana)

        df_sem = pd.read_sql_query("""
            SELECT t.id, t.dia, t.ordem, t.bloco as Bloco, m.nome as Matéria, t.nome as Tópico,
                   t.minutos_planejados as Previsto_min, t.minutos_estudados as Estudado_min, t.status as Status
            FROM topicos t JOIN materias m ON t.materia_id = m.id
            WHERE m.meta_id = ? AND t.semana = ?
            ORDER BY t.dia, t.ordem
        """, conn, params=(meta_id_cr, int(semana_sel)))

        if df_sem.empty:
            st.info("Nenhum bloco nesta semana.")
        else:
            previsto = int(df_sem['Previsto_min'].fillna(0).sum())
            estudado = int(df_sem['Estudado_min'].fillna(0).sum())
            concluidos = int((df_sem['Status'] == 'Concluído').sum())
            k1, k2, k3 = st.columns(3)
            k1.metric("Blocos concluídos", f"{concluidos}/{len(df_sem)}")
            k2.metric("Horas estudadas", f"{estudado / 60:.1f} h", f"de {previsto / 60:.1f} h previstas", delta_color="off")
            k3.progress(min(1.0, concluidos / len(df_sem)))

            df_sem['Dia'] = df_sem['dia'].apply(lambda d: DIAS_SEMANA[int(d)])
            df_sem['Tópico'] = df_sem['Tópico'].apply(lambda n: n.split(' · ', 1)[-1])
            df_sem['Estudado_min'] = df_sem['Estudado_min'].fillna(0).astype(int)

            st.caption("Altere o Status e os minutos estudados direto na tabela e clique em Salvar.")
            editado = st.data_editor(
                df_sem[['id', 'Dia', 'Bloco', 'Matéria', 'Tópico', 'Previsto_min', 'Estudado_min', 'Status']],
                column_config={
                    "id": None,
                    "Previsto_min": st.column_config.NumberColumn("Previsto (min)"),
                    "Estudado_min": st.column_config.NumberColumn("Estudado (min)", min_value=0, max_value=600, step=5),
                    "Status": st.column_config.SelectboxColumn("Status", options=["Pendente", "Parcial", "Concluído"], required=True)
                },
                disabled=["Dia", "Bloco", "Matéria", "Tópico", "Previsto_min"],
                hide_index=True,
                use_container_width=True,
                key=f"editor_semana_{meta_id_cr}_{semana_sel}"
            )

            if st.button("💾 Salvar a semana"):
                for _, row in editado.iterrows():
                    salvar_status_topico(conn, row['id'], row['Status'], int(row['Estudado_min'] or 0))
                avisar("Semana salva! O Dashboard já foi atualizado.", "success")
                st.rerun()
            
            st.markdown("---")
            st.subheader("📌 Pedir orientações desta semana ao Claude")
            df_ped = pd.read_sql_query("""
                SELECT m.nome as materia, t.nome as topico, t.dia, t.bloco, t.minutos_planejados
                FROM topicos t JOIN materias m ON t.materia_id = m.id
                WHERE m.meta_id = ? AND t.semana = ? ORDER BY t.dia, t.ordem
            """, conn, params=(meta_id_cr, int(semana_sel)))
            vistos, linhas_ped, ja_tem = set(), [], 0
            for _, r in df_ped.iterrows():
                chave = (r["materia"], topico_sem_prefixo(r["topico"]))
                if chave in vistos:
                    continue
                vistos.add(chave)
                if buscar_orientacao(conn, r["materia"], r["topico"]):
                    ja_tem += 1
                    continue
                linhas_ped.append(f'- {DIAS_SEMANA[int(r["dia"])]} · {r["bloco"]} ({int(r["minutos_planejados"] or 0)} min) · '
                                  f'materia: "{chave[0]}" · topico: "{chave[1]}"')
            if not linhas_ped:
                st.success("Todos os blocos desta semana já têm orientação.")
            else:
                st.caption(f"{len(linhas_ped)} blocos sem orientação ({ja_tem} já têm). Copie o pedido e cole na conversa com o Claude.")
                pedido_or = "\n".join([
                    f"PEDIDO DE ORIENTAÇÕES – {meta_sel_cr} – semana {semana_sel}",
                    "",
                    "Claude, prepare as orientações de estudo destes blocos (quais artigos ou itens estudar, o que priorizar "
                    "e como dividir o tempo do bloco), conferindo os artigos no texto atualizado da lei. Devolva um arquivo "
                    ".json no formato de orientações do meu app, usando exatamente a matéria e o tópico abaixo:",
                    "",
                    *linhas_ped])
                st.code(pedido_or, language=None)

# =============================================================================
# MENU 3: REGISTRAR QUESTÕES
# =============================================================================
def _pg_sim_pedir():
    import json as _json
    st.subheader("🎯 Pedir um simulado do que já estudei")
    st.write("O app junta os assuntos que você marcou como estudados e monta um pedido de simulado. "
             "Copie o pedido e cole na conversa com o Claude: ele cria o simulado só com esses assuntos.")
    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    if df_metas.empty:
        st.info("Nenhum objetivo cadastrado ainda.")
    else:
        meta_sim = escolher_objetivo(df_metas["nome"].tolist(), "Objetivo:", "obj_simped")
        meta_sim_id = int(df_metas[df_metas["nome"] == meta_sim]["id"].values[0])
        
        # pesos e banca vindos do edital salvo (se houver)
        pesos_ed, banca, materias_edital = {}, "", []
        c = conn.cursor()
        c.execute("SELECT conteudo FROM editais WHERE nome = ?", (meta_sim,))
        res_ed = c.fetchone()
        if res_ed:
            ed = _json.loads(res_ed[0])
            banca = ed.get("banca", "")
            for m in ed.get("materias", []):
                if m.get("tipo") != "redacao":
                    pesos_ed[m["nome"]] = float(m.get("pontos", 1))
                    materias_edital.append(m["nome"])
        elif meta_sim == CRONO_META_NOME:
            banca = "Instituto AOCP"
            pesos_ed = {LEG: 10, CF: 8, ADM: 7, DPM: 5, PORT: 5, "Estatística": 5, "Informática": 5,
                        "Língua Estrangeira": 5, "Matemática": 5, "Física": 5, "Química": 5, "Biologia": 5}
            materias_edital = list(pesos_ed)
        
        o1, o2 = st.columns(2)
        with o1:
            n_questoes = st.number_input("Quantas questões?", min_value=5, max_value=100, value=40, step=5)
            incluir_parc = st.checkbox("Incluir assuntos marcados como 'Parcial'", value=True)
        with o2:
            banca_txt = st.text_input("Estilo da banca:", value=banca or "Instituto AOCP")
            modo = st.radio("Distribuir as questões:", ["Pelo peso no edital", "Igual entre as matérias"],
                            horizontal=False, index=0 if pesos_ed else 1)
        
        estudados = assuntos_estudados(conn, meta_sim_id, incluir_parc)
        if not estudados:
            st.warning("Nenhum assunto marcado como estudado ainda. Marque os blocos como 'Concluído' "
                       "em '📅 Hoje' ou '🗓️ Cronograma'.")
        else:
            todas = materias_edital or list(estudados)
            escolhidas = st.multiselect("Matérias que entram no simulado:", list(estudados), default=list(estudados))
            pesos_uso = pesos_ed if (modo == "Pelo peso no edital" and pesos_ed) else {}
            dist = distribuir_questoes(escolhidas, pesos_uso, int(n_questoes))
            
            st.subheader("O que entra no simulado")
            linhas = []
            for m in escolhidas:
                linhas.append({"Matéria": m, "Questões": dist.get(m, 0), "Assuntos estudados": len(estudados[m])})
            st.dataframe(pd.DataFrame(linhas), use_container_width=True, hide_index=True)
            faltando = [m for m in todas if m not in estudados]
            if faltando:
                st.caption("Ainda sem nenhum assunto estudado (ficam de fora): " + ", ".join(faltando))
            
            # monta o pedido
            hoje_txt = hoje_local().strftime("%d/%m/%Y")
            partes_txt = [
                f"PEDIDO DE SIMULADO – {meta_sim} – gerado pelo meu app em {hoje_txt}",
                "",
                f"Claude, monte um simulado de {sum(dist.get(m, 0) for m in escolhidas)} questões no estilo {banca_txt}, "
                "em formato de quiz interativo (alternativas de A a E, correção na hora e comentário com o artigo ou a fonte).",
                "Cobre SOMENTE os assuntos listados abaixo, que são os que eu já estudei. Não inclua nenhum outro assunto.",
                "Use questões reais de concursos anteriores quando houver e complete com questões inéditas no estilo da banca, indicando a origem de cada uma.",
                "Confira cada gabarito no texto da lei ou na fonte. No final, mostre meus acertos por matéria e por assunto, para eu registrar no app.",
                "",
                "ASSUNTOS ESTUDADOS (matéria – nº de questões):",
            ]
            for m in escolhidas:
                partes_txt.append(f"")
                partes_txt.append(f"{m} – {dist.get(m, 0)} questões")
                for a in estudados[m]:
                    partes_txt.append(f"  • {a}")
            pedido = "\n".join(partes_txt)
            
            st.subheader("Pedido para o Claude")
            st.caption("Toque no ícone de copiar no canto da caixa abaixo e cole na conversa com o Claude.")
            st.code(pedido, language=None)
            st.download_button("⬇️ Baixar o pedido (.txt)", data=pedido,
                               file_name=f"pedido_simulado_{hoje_local():%Y-%m-%d}.txt", mime="text/plain")

def _pg_sim_resultados():
    import altair as alt
    st.subheader("📥 Resultados dos simulados")
    st.caption("Só entram aqui os simulados, feitos sem consulta. As questões do dia a dia continuam em "
               "📊 Desempenho → 📈 Evolução, separadas.")
    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    if df_metas.empty:
        st.info("Nenhum objetivo cadastrado ainda.")
    else:
        meta_s = escolher_objetivo(df_metas["nome"].tolist(), "Objetivo:", "obj_simres")
        meta_s_id = int(df_metas[df_metas["nome"] == meta_s]["id"].values[0])
        sims, itens_t = dados_simulados(conn, meta_s_id, com_total=True)
        itens = itens_t[itens_t["materia"] != SIM_TOTAL].reset_index(drop=True) if not itens_t.empty else itens_t
        with st.expander("📥 Lançar um simulado (colar o texto do “Copiar resultado”)", expanded=sims.empty):
            importar_simulado_ui(conn, meta_s_id)
        with st.expander("✍️ Lançar simulado de outro lugar (só o total de acertos e erros)"):
            lancar_simulado_total_ui(conn, meta_s_id)

        if sims.empty or itens_t.empty:
            st.info("Nenhum simulado lançado ainda. Faça o simulado com o Claude, toque em “📋 Copiar resultado” "
                    "e cole no quadro acima.")
        else:
            COR_BOM, AZUL = "#0ca30c", "#256abf"
            def emo(p, n):
                if p is None or n == 0:
                    return "–"
                return ("🔴 " if p < 0.5 else "🟡 " if p < 0.75 else "🟢 ") + f"{p:.0%}"

            g = itens_t.groupby("simulado_id")[["acertos", "respondidas"]].sum()   # totais incluem os lançados só pelo total
            sims = sims.merge(g, left_on="id", right_index=True, how="left").fillna({"acertos": 0, "respondidas": 0})
            sims["pct"] = sims["acertos"] / sims["respondidas"].where(sims["respondidas"] > 0)
            sims["n"] = range(1, len(sims) + 1)
            sims["rotulo"] = [f"S{k} · {pd.to_datetime(dt).strftime('%d/%m')}" for k, dt in zip(sims["n"], sims["data"])]
            ult = sims.iloc[-1]
            ant = sims.iloc[-2] if len(sims) > 1 else None

            # ---------- nota projetada (último dado de cada matéria) ----------
            cfg = config_prova(conn, meta_s_id)
            ordem = {sid: k for k, sid in enumerate(sims["id"])}
            itens["ordem"] = itens["simulado_id"].map(ordem)
            pm = itens.groupby(["materia", "ordem"])[["acertos", "respondidas"]].sum().reset_index()
            ult_mat = pm[pm["respondidas"] > 0].sort_values("ordem").groupby("materia").tail(1).set_index("materia")
            pts, possiveis, sem_dado = 0.0, 0.0, []
            if cfg:
                for mat, q in cfg["questoes"].items():
                    if mat in ult_mat.index:
                        r = ult_mat.loc[mat]
                        pts += q * r["acertos"] / r["respondidas"]
                        possiveis += q
                    else:
                        sem_dado.append(mat)

            c1, c2, c3 = st.columns(3)
            c1.metric("Último simulado", f"{ult['pct']:.0%}" if pd.notna(ult["pct"]) else "–",
                      delta=(f"{(ult['pct'] - ant['pct']) * 100:+.0f} pontos percentuais" if ant is not None and pd.notna(ant["pct"]) else None))
            c2.metric("Simulados feitos", len(sims))
            if cfg and possiveis:
                c3.metric("Nota projetada", f"{pts:.1f} de {possiveis:.0f}",
                          help="Usa o último resultado de cada matéria nos simulados, com o número de questões dela na prova.")
            if cfg and possiveis:
                tot_prova = sum(cfg["questoes"].values())
                st.caption(f"Nota projetada só nas matérias que já caíram em simulado ({possiveis:.0f} das {tot_prova:.0f} questões da prova)."
                           + (f" Ainda sem simulado: {', '.join(sem_dado)}." if sem_dado else ""))
                if cfg.get("blocos") and cfg.get("min_bloco_pct"):
                    for bloco, mats in cfg["blocos"].items():
                        qs = [m for m in mats if m in ult_mat.index]
                        if not qs:
                            continue
                        pb = sum(cfg["questoes"][m] * ult_mat.loc[m, "acertos"] / ult_mat.loc[m, "respondidas"] for m in qs)
                        qb = sum(cfg["questoes"][m] for m in qs)
                        if pb / qb < cfg["min_bloco_pct"]:
                            st.error(f"⚠️ {bloco}: {pb / qb:.0%} nas matérias avaliadas, abaixo do mínimo de "
                                     f"{cfg['min_bloco_pct']:.0%} do edital. É o ponto mais urgente.")
                zeradas = [m for m in ult_mat.index if ult_mat.loc[m, "acertos"] == 0 and m in cfg["questoes"]]
                if zeradas and cfg.get("zerar"):
                    st.error("⚠️ Zerou no último simulado: " + ", ".join(zeradas) + ". No edital, zerar uma matéria elimina.")

            # ---------- evolução ----------
            st.subheader("📈 Evolução geral")
            graf = sims.dropna(subset=["pct"]).assign(pct100=lambda d: d["pct"] * 100)
            linha = alt.Chart(graf).mark_line(point=alt.OverlayMarkDef(size=80), color=AZUL, strokeWidth=3).encode(
                x=alt.X("rotulo:N", sort=list(graf["rotulo"]), title=None, axis=alt.Axis(labelAngle=0)),
                y=alt.Y("pct100:Q", title="% de acerto", scale=alt.Scale(domain=[0, 100])),
                tooltip=[alt.Tooltip("nome:N", title="Simulado"), alt.Tooltip("pct100:Q", title="% de acerto", format=".0f"),
                         alt.Tooltip("acertos:Q", title="Acertos"), alt.Tooltip("respondidas:Q", title="Respondidas")])
            ref = alt.Chart(pd.DataFrame({"y": [75]})).mark_rule(color=COR_BOM, strokeDash=[5, 4]).encode(y="y:Q")
            st.altair_chart(linha + ref, use_container_width=True)
            st.caption("Linha verde tracejada = 75%, a faixa “forte”.")

            # ---------- por matéria ----------
            st.subheader("📚 Por matéria em cada simulado")
            pm["pct"] = pm["acertos"] / pm["respondidas"].where(pm["respondidas"] > 0)
            rot = dict(zip(range(len(sims)), sims["rotulo"]))
            tab = {}
            for mat, grp in pm.groupby("materia"):
                linha_m = {"Matéria": mat}
                for _, r in grp.iterrows():
                    linha_m[rot[r["ordem"]]] = emo(r["pct"], r["respondidas"])
                validos = grp[grp["respondidas"] > 0].sort_values("ordem")
                if len(validos) >= 2:
                    dif = (validos.iloc[-1]["pct"] - validos.iloc[-2]["pct"]) * 100
                    linha_m["Tendência"] = ("↗️ " if dif >= 5 else "↘️ " if dif <= -5 else "➡️ ") + f"{dif:+.0f} p.p."
                else:
                    linha_m["Tendência"] = "– (1 simulado)"
                tot_a, tot_r = validos["acertos"].sum(), validos["respondidas"].sum()
                linha_m["Geral"] = emo(tot_a / tot_r if tot_r else None, tot_r)
                linha_m["Questões"] = int(tot_r)
                tab[mat] = linha_m
            df_tab = pd.DataFrame(list(tab.values()))
            colunas = ["Matéria"] + list(sims["rotulo"]) + ["Geral", "Tendência", "Questões"]
            st.dataframe(df_tab.reindex(columns=[c for c in colunas if c in df_tab.columns]).fillna("–"),
                         use_container_width=True, hide_index=True)
            st.caption("🔴 abaixo de 50% · 🟡 de 50% a 74% · 🟢 75% ou mais. Tendência = último simulado comparado ao anterior.")

            try:
                painel_pontos_fracos(conn, meta_s_id)   # NOVO (28/11/2026)
            except Exception as _e:
                st.caption(f"(Pontos fracos indisponíveis: {_e})")

            # ---------- estudo × simulado ----------
            st.subheader("🔍 Estudo × simulado")
            st.caption("Compara o seu acerto nas questões do dia a dia (com material à mão) com o acerto nos simulados (sem consulta). "
                       "Se cai muito no simulado, o assunto ainda não está firme: precisa de revisão, não de matéria nova.")
            ex = pd.read_sql_query("""SELECT m.nome AS materia, SUM(e.acertos) AS a, SUM(e.acertos + e.erros) AS n
                                      FROM exercicios e JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                                      WHERE m.meta_id = ? GROUP BY m.nome""", conn, params=(meta_s_id,)).set_index("materia")
            sm = itens.groupby("materia")[["acertos", "respondidas"]].sum()
            comp = []
            for mat, r in sm.iterrows():
                if r["respondidas"] == 0:
                    continue
                ps = r["acertos"] / r["respondidas"]
                pe = (ex.loc[mat, "a"] / ex.loc[mat, "n"]) if mat in ex.index and ex.loc[mat, "n"] else None
                ne = int(ex.loc[mat, "n"]) if mat in ex.index else 0
                if pe is None or ne < 10:
                    leitura = "⚪ pouca questão no dia a dia para comparar"
                elif r["respondidas"] < 5:
                    leitura = "⚪ pouca questão no simulado para comparar"
                elif pe - ps >= 0.15:
                    leitura = "⚠️ aprendizado frágil: revisar"
                elif ps - pe >= 0.10:
                    leitura = "🟢 rende mais sem consulta"
                else:
                    leitura = "✅ coerente"
                comp.append({"Matéria": mat, "Dia a dia": f"{pe:.0%} ({ne} q.)" if pe is not None else "–",
                             "Simulados": f"{ps:.0%} ({int(r['respondidas'])} q.)",
                             "Diferença": f"{(ps - pe) * 100:+.0f} p.p." if pe is not None else "–", "Leitura": leitura})
            st.dataframe(pd.DataFrame(comp), use_container_width=True, hide_index=True)

            # ---------- certeza ----------
            com_cert = itens.dropna(subset=["certeza_resp"])
            if not com_cert.empty and com_cert["certeza_resp"].sum() + com_cert["chute_resp"].fillna(0).sum() > 0:
                st.subheader("🎯 Certeza nas respostas")
                ca, cr = int(com_cert["certeza_acertos"].sum()), int(com_cert["certeza_resp"].sum())
                ha, hr = int(com_cert["chute_acertos"].fillna(0).sum()), int(com_cert["chute_resp"].fillna(0).sum())
                k1, k2, k3 = st.columns(3)
                k1.metric("Acerto quando teve certeza", f"{ca / cr:.0%}" if cr else "–", help=f"{ca} de {cr}")
                k2.metric("Acertos no chute", ha, help=f"de {hr} chutes")
                tot_ac = int(com_cert["acertos"].sum())
                k3.metric("Acerto “firme”", f"{(tot_ac - ha) / int(com_cert['respondidas'].sum()):.0%}",
                          help="Acertos descontando os que foram chute.")
                if cr and ca / cr < 0.85:
                    st.warning("Você errou várias questões em que marcou “certeza”. Isso indica conceito aprendido errado: "
                               "vale reler a lei ou a teoria desses assuntos, e não só fazer mais questões.")
                cm = com_cert.groupby("materia")[["certeza_acertos", "certeza_resp", "chute_acertos", "chute_resp"]].sum()
                st.dataframe(pd.DataFrame([{"Matéria": m, "Acerto com certeza": f"{r['certeza_acertos'] / r['certeza_resp']:.0%} ({int(r['certeza_resp'])} q.)" if r["certeza_resp"] else "–",
                                            "Acertos no chute": f"{int(r['chute_acertos'])} de {int(r['chute_resp'])}"}
                                           for m, r in cm.iterrows()]), use_container_width=True, hide_index=True)

            # ---------- assuntos ----------
            st.subheader("📝 Assuntos para revisar primeiro")
            pa = itens.groupby(["materia", "assunto"])[["acertos", "respondidas"]].sum().reset_index()
            pa = pa[pa["respondidas"] >= 2]
            if pa.empty:
                st.caption("Ainda não há assuntos com 2 ou mais questões nos simulados.")
            else:
                pa["pct"] = pa["acertos"] / pa["respondidas"]
                pa["erros"] = pa["respondidas"] - pa["acertos"]
                pa = pa.sort_values(["pct", "erros"], ascending=[True, False]).head(10)
                st.dataframe(pd.DataFrame({"Matéria": pa["materia"], "Assunto": pa["assunto"],
                                           "Acerto": [emo(p, n) for p, n in zip(pa["pct"], pa["respondidas"])],
                                           "Erros": pa["erros"].astype(int), "Questões": pa["respondidas"].astype(int)}),
                             use_container_width=True, hide_index=True)

            # ---------- gerenciar ----------
            with st.expander("🗑️ Apagar um simulado lançado errado"):
                opc = {f"{r['rotulo']} – {r['nome']}": int(r["id"]) for _, r in sims.iterrows()}
                esc = st.selectbox("Simulado", list(opc), key="sim_apagar_sel")
                if st.button("Apagar este simulado", key="sim_apagar_btn"):
                    conn.execute("DELETE FROM simulado_itens WHERE simulado_id = ?", (opc[esc],))
                    conn.execute("DELETE FROM simulados WHERE id = ?", (opc[esc],))
                    conn.commit()
                    avisar(f"Simulado apagado: {esc}.")
                    st.rerun()


# -----------------------------------------------------------------------------
# NOVO (20/12/2026): PEDIDO DE CADERNO AVULSO (fora dos blocos), com o desempenho do aluno no assunto.
# Usado na aba 📝 Questões e em 📊 Desempenho → 🧠 Prioridades.
# -----------------------------------------------------------------------------
def _mesmo_assunto(a, b):
    a, b = str(a or "").strip().lower(), str(b or "").strip().lower()
    return bool(a) and bool(b) and (a == b or a in b or b in a)

def desempenho_do_assunto(conn, meta_id, materia, assunto):
    """Números do aluno num assunto: questões do dia a dia, simulados, erros com certeza, chutes certos e erros pendentes."""
    import json as _js
    r = {"resp_dia": 0, "ac_dia": 0, "resp_sim": 0, "ac_sim": 0, "err_cert": 0, "chute_ok": 0, "ultima": None}
    try:
        ex = conn.execute("""SELECT t.nome, e.data, e.acertos, e.erros, e.detalhes FROM exercicios e
                             JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                             WHERE m.meta_id = ? AND m.nome = ?""", (int(meta_id), materia)).fetchall()
    except Exception:
        ex = []
    for nome, data, ac, er, det in ex:
        d = None
        if isinstance(det, str) and det.strip():
            try:
                d = _js.loads(det)
            except Exception:
                d = None
        usou = False
        if d and d.get("itens"):
            for it in d["itens"]:
                a = it.get("a") or limpar_nome_topico(nome)
                if _mesmo_assunto(a, assunto):
                    r["resp_dia"] += _int0(it.get("resp")); r["ac_dia"] += _int0(it.get("ac"))
                    r["err_cert"] += max(0, _int0(it.get("cresp")) - _int0(it.get("cac"))); r["chute_ok"] += _int0(it.get("hac"))
                    usou = True
        elif any(_mesmo_assunto(x, assunto) for x in limpar_nome_topico(nome).split(" | ")):
            r["resp_dia"] += _int0(ac) + _int0(er); r["ac_dia"] += _int0(ac); usou = True
        if usou and data and (r["ultima"] is None or str(data) > r["ultima"]):
            r["ultima"] = str(data)[:10]
    try:
        sims, itens = dados_simulados(conn, meta_id)
        if not itens.empty:
            for _, x in itens.iterrows():
                if x["materia"] == materia and _mesmo_assunto(x["assunto"], assunto):
                    r["resp_sim"] += _int0(x["respondidas"]); r["ac_sim"] += _int0(x["acertos"])
                    r["err_cert"] += max(0, _int0(x.get("certeza_resp")) - _int0(x.get("certeza_acertos")))
                    r["chute_ok"] += _int0(x.get("chute_acertos"))
    except Exception:
        pass
    return r

def erros_do_assunto(conn, meta_id, materia, assunto, limite=6):
    """Questões erradas ainda ativas no 📕 Caderno de erros, para o Claude cobrar o mesmo ponto de outro jeito."""
    import json as _js
    try:
        _criar_tabelas_erros(conn)
        rows = conn.execute("""SELECT assunto, enunciado, texto, alternativas, correta, qid FROM caderno_erros
                               WHERE meta_id = ? AND materia = ? AND COALESCE(status, 'ativa') = 'ativa'
                               ORDER BY id DESC""", (int(meta_id), materia)).fetchall()
    except Exception:
        return []
    out = []
    for a, enun, texto, alts, correta, qid in rows:
        if not _mesmo_assunto(a, assunto):
            continue
        e = " ".join(_re.sub(r"<[^>]+>", " ", str(enun or texto or "")).split())
        certa = ""
        try:
            lst = _js.loads(alts) if isinstance(alts, str) else (alts or [])
            certa = " ".join(_re.sub(r"<[^>]+>", " ", str(lst[int(correta)])).split()) if lst else ""
        except Exception:
            certa = ""
        out.append({"enunciado": e[:220] + ("…" if len(e) > 220 else ""), "certa": certa[:120], "qid": qid})
        if len(out) >= limite:
            break
    return out

def codigos_ja_vistos(conn, meta_id, materia):
    """Códigos do banco das questões que o aluno já errou (para não repetir)."""
    try:
        _criar_tabelas_erros(conn)
        return [q for (q,) in conn.execute("SELECT DISTINCT qid FROM caderno_erros WHERE meta_id = ? AND materia = ? "
                                            "AND qid IS NOT NULL AND qid <> ''", (int(meta_id), materia)).fetchall()]
    except Exception:
        return []

def texto_pedido_avulso(conn, meta_id, materia, assuntos, recorte="", n_questoes=20, mirar=True):
    mapa = mapa_assuntos_topicos(conn, meta_id).get(materia, {})
    nomes = dict(conn.execute("SELECT t.id, t.nome FROM topicos t JOIN materias m ON t.materia_id = m.id WHERE m.meta_id = ?",
                              (int(meta_id),)).fetchall())
    estudados = set(assuntos_estudados(conn, meta_id).get(materia, []))
    linhas = ["CADERNO DE QUESTÕES",
              f"Matéria: {materia}",
              "Assunto(s): " + " | ".join(assuntos)]
    if recorte.strip():
        linhas.append(f"Recorte que eu quero: {recorte.strip()}")
    itens = []
    for a in assuntos:
        tid = mapa.get(a)
        if tid and tid in nomes:
            for it in edital_cfo.itens_do_bloco(materia, nomes[tid]) or []:
                if it not in itens:
                    itens.append(it)
    if itens:
        linhas.append("Itens do edital: " + " · ".join(itens))
    linhas += [f"Quantidade: {n_questoes} questões, nível médio e difícil (no máximo 10% fácil)",
               "Pedido avulso (aba 📝 Questões do app), fora dos blocos do cronograma.",
               "",
               "MEU DESEMPENHO NESTE(S) ASSUNTO(S) (dados do app):"]
    tem_dado, erros_todos = False, []
    for a in assuntos:
        d = desempenho_do_assunto(conn, meta_id, materia, a)
        partes = []
        if d["resp_dia"]:
            partes.append(f"{d['resp_dia']} questões no dia a dia ({d['ac_dia'] / d['resp_dia']:.0%} de acerto)")
        if d["resp_sim"]:
            partes.append(f"{d['resp_sim']} em simulados ({d['ac_sim'] / d['resp_sim']:.0%})")
        if d["err_cert"]:
            partes.append(f"{d['err_cert']} erro(s) marcando \"tenho certeza\"")
        if d["chute_ok"]:
            partes.append(f"{d['chute_ok']} acerto(s) no chute")
        if d["ultima"]:
            partes.append(f"últimas questões em {datetime.date.fromisoformat(d['ultima']):%d/%m}")
        if partes:
            tem_dado = True
        situ = "" if a in estudados else " [ainda não marquei este assunto como estudado no cronograma]"
        linhas.append(f"- {a}: " + ("; ".join(partes) if partes else "ainda sem questões registradas") + situ)
        for e in erros_do_assunto(conn, meta_id, materia, a):
            erros_todos.append((a, e))
    if erros_todos:
        linhas += ["", "QUESTÕES QUE ERREI E AINDA ESTÃO NO MEU CADERNO DE ERROS (não repita estas; cobre os mesmos pontos de outro jeito):"]
        for k, (a, e) in enumerate(erros_todos, 1):
            linhas.append(f"{k}. [{a}] {e['enunciado']}" + (f" → certa: {e['certa']}" if e["certa"] else ""))
    vistos = codigos_ja_vistos(conn, meta_id, materia)
    if vistos:
        linhas.append("Códigos do banco que já vi (não repetir): " + " · ".join(vistos[:40]))
    linhas.append("")
    if mirar and (tem_dado or erros_todos):
        linhas.append("FOCO: use cerca de 60% das questões nos pontos em que eu erro (os números e as questões erradas "
                      "acima, inclusive erros com certeza e acertos no chute) e 40% no restante do assunto, para não deixar buraco.")
    else:
        linhas.append("FOCO: cubra o(s) assunto(s) por igual" + ("" if tem_dado else " (ainda não tenho dados de questões aqui)") + ".")
    linhas.append("Prioridade para questões de provas reais (de preferência Instituto AOCP; se faltarem, outras bancas de nível "
                  "médio ou difícil); complete com elaboradas no estilo AOCP, marcadas como tal. Respeite o que o edital do "
                  "CFO CBMPE cobra. Quiz interativo no padrão dos meus cadernos (NOME começando com \"Caderno\"), com "
                  "comentário de cada alternativa e o 📋 Copiar resultado para eu colar na aba 📝 Questões.")
    return "\n".join(linhas)

def ui_pedido_avulso(conn, meta_id, materia, chave, assuntos_padrao=None):
    """Formulário: escolher assunto(s), recorte e quantidade → botão de copiar o pedido."""
    mapa = mapa_assuntos_topicos(conn, meta_id).get(materia, {})
    estudados = assuntos_estudados(conn, meta_id).get(materia, [])
    todos = [a for a in mapa if not any(g in a.lower() for g in TOPICOS_GENERICOS)]
    ordem = [a for a in estudados if a in todos] + [a for a in todos if a not in estudados]
    if not ordem:
        st.info("Esta matéria ainda não tem assuntos no cronograma.")
        return
    for a in (assuntos_padrao or []):
        if a not in ordem:
            ordem.append(a)   # assunto que veio de simulado com nome diferente do cronograma
    rot = {a: (f"✅ {a}" if a in estudados else a) for a in ordem}
    padrao = [a for a in (assuntos_padrao or []) if a in ordem]
    sel = st.multiselect("Assunto(s) do caderno", ordem, default=padrao, format_func=lambda a: rot[a],
                         key=f"pav_ass_{chave}", help="✅ = assunto que você já estudou. Pode marcar mais de um.")
    recorte = st.text_input("Recorte (opcional)", key=f"pav_rec_{chave}",
                            placeholder="ex.: só separatrizes e box plot; arts. 38 a 47")
    c1, c2 = st.columns([2, 1])
    with c1:
        n_q = st.select_slider("Quantidade de questões", options=[10, 15, 20, 25, 30, 40], value=20, key=f"pav_n_{chave}")
    with c2:
        mirar = st.toggle("🎯 Mirar nos meus erros", value=True, key=f"pav_mir_{chave}",
                          help="O pedido leva seu desempenho e as questões que você errou, para o caderno focar onde você erra.")
    if not sel:
        st.caption("Marque pelo menos um assunto para montar o pedido.")
        return
    ped = texto_pedido_avulso(conn, meta_id, materia, sel, recorte, n_q, mirar)
    botao_copiar(ped, f"pav_{chave}_{abs(hash(ped)) % 10**8}")
    st.caption("Depois de copiar, cole na conversa com o Claude no projeto CONCURSO CBMPE. Ele devolve o caderno em quiz; "
               "no fim, toque em 📋 Copiar resultado e cole aqui em 📝 Questões → 📥 Colar resultado do quiz.")
    if st.toggle("👀 Ver o texto do pedido", key=f"pav_ver_{chave}"):
        st.text_area("Pedido", value=ped, height=260, key=f"pav_txt_{chave}", label_visibility="collapsed")


def _pg_questoes():
    st.header("📝 Questões")
    
    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    
    if df_metas.empty:
        st.warning("Cadastre um Objetivo e Matérias no menu '⚙️ Gerenciador' antes de lançar exercícios.")
    else:
        meta_sel = escolher_objetivo(df_metas['nome'].tolist(), "Objetivo:", "obj_quest")
        meta_id = df_metas[df_metas['nome'] == meta_sel]['id'].values[0]

        st.caption("Resultado de simulado não entra aqui: lance em 🏁 Simulados, que acompanha os simulados à parte.")
        min_cron = cronometro_questoes(int(meta_id))

        df_mat = pd.read_sql_query("SELECT id, nome FROM materias WHERE meta_id = ?", conn, params=(int(meta_id),))
        
        if df_mat.empty:
            st.warning("Nenhuma matéria cadastrada para este objetivo.")
        else:
            mat_sel = st.selectbox("Selecione a Matéria", df_mat['nome'].tolist())
            mat_id = df_mat[df_mat['nome'] == mat_sel]['id'].values[0]
            
            df_top = pd.read_sql_query("SELECT id, nome FROM topicos WHERE materia_id = ? ORDER BY COALESCE(semana, 0), COALESCE(dia, 0), COALESCE(ordem, 0), id", conn, params=(int(mat_id),))
            
            modo_reg = st.radio("O que quer fazer?",
                                ["🎯 Pedir caderno", "📥 Colar resultado do quiz (caderno)", "Um tópico só",
                                 "Vários tópicos (bateria mista)", "📕 Refazer meus erros"],
                                horizontal=True, key="ex_modo")
            if modo_reg.startswith("🎯"):
                ui_pedido_avulso(conn, int(meta_id), mat_sel, "menu")
            elif modo_reg.startswith("📕"):
                quiz_caderno_erros(conn, int(meta_id), "menu", materia=mat_sel, limite=15)
            elif df_top.empty:
                st.warning("Nenhum tópico cadastrado nesta matéria.")
            elif modo_reg.startswith("📥"):
                importar_caderno_ui(conn, int(meta_id), df_top, "menu", materia_nome=mat_sel)
                historico_cadernos(conn, [int(x) for x in df_top["id"]], "menu")
            elif modo_reg.startswith("Vários"):
                registrar_bateria_mista(conn, df_top, mat_sel, int(meta_id), min_cron)
            else:
                topico_sel = st.selectbox("Selecione o Tópico", df_top['nome'].tolist())
                topico_id = df_top[df_top['nome'] == topico_sel]['id'].values[0]

                with st.form("form_ex", clear_on_submit=True):
                    col_a, col_b = st.columns(2)
                    with col_a: acertos = st.number_input("Número de Acertos", min_value=0, value=0, step=1)
                    with col_b: erros = st.number_input("Número de Erros", min_value=0, value=0, step=1)
                    min_q = st.number_input("⏱️ Minutos resolvendo (entra no seu tempo de estudo de hoje)",
                                            min_value=0, max_value=600, value=int(min_cron), step=5)

                    if st.form_submit_button("💾 Salvar Desempenho"):
                        if acertos + erros == 0:
                            avisar("Nada foi salvo: informe pelo menos 1 acerto ou 1 erro.", "warning")
                        else:
                            try:
                                c = conn.cursor()
                                c.execute("INSERT INTO exercicios (data, topico_id, acertos, erros) VALUES (?, ?, ?, ?)",
                                          (hoje_local().strftime('%Y-%m-%d'), int(topico_id), int(acertos), int(erros)))
                                conn.commit()
                                novo_id = c.lastrowid
                                conf = conn.execute("SELECT acertos, erros FROM exercicios WHERE id = ?", (novo_id,)).fetchone()
                                if conf and conf[0] == int(acertos) and conf[1] == int(erros):
                                    total = conf[0] + conf[1]
                                    m_ok = gravar_tempo_questoes(conn, int(meta_id), int(topico_id), min_q, f"ex:{novo_id}")
                                    avisar(f"Salvo e conferido no banco: {conf[0]} acertos e {conf[1]} erros "
                                           f"({round(100 * conf[0] / total)}% de acerto) em \"{topico_sel.split(' · ', 1)[-1]}\""
                                           + (f" · ⏱️ {m_ok} min somados ao seu estudo de hoje." if m_ok else "."))
                                else:
                                    avisar("O app tentou salvar, mas não encontrou o registro ao conferir o banco. Tente de novo.", "error")
                            except Exception as e:
                                avisar(f"NÃO foi salvo. Erro: {e}", "error")
                        st.rerun()

                # Histórico: prova de que o registro está no banco
                st.markdown("#### 📚 Seus registros neste tópico")
                df_reg = pd.read_sql_query(
                    "SELECT id, data, acertos, erros FROM exercicios WHERE topico_id = ? ORDER BY id DESC",
                    conn, params=(int(topico_id),))
                if df_reg.empty:
                    st.info("Nenhum registro salvo neste tópico ainda.")
                else:
                    tot_a, tot_e = int(df_reg['acertos'].sum()), int(df_reg['erros'].sum())
                    st.write(f"**Total:** {tot_a} acertos · {tot_e} erros · "
                             f"**{round(100 * tot_a / max(1, tot_a + tot_e))}%** de acerto em {len(df_reg)} registro(s).")
                    mostrar = df_reg.copy()
                    mostrar['data'] = pd.to_datetime(mostrar['data']).dt.strftime('%d/%m/%Y')
                    mostrar.columns = ['Nº', 'Data', 'Acertos', 'Erros']
                    st.dataframe(mostrar, hide_index=True, use_container_width=True)
                    with st.expander("🗑️ Apagar um registro lançado errado"):
                        opcoes = {f"Nº {r.id} · {pd.to_datetime(r.data):%d/%m/%Y} · {r.acertos} acertos, {r.erros} erros": int(r.id)
                                  for r in df_reg.itertuples()}
                        escolha = st.selectbox("Registro", list(opcoes.keys()), key="ex_apagar_sel")
                        if st.button("Apagar este registro", key="ex_apagar_btn"):
                            try:
                                conn.execute("DELETE FROM sessoes WHERE ref = ? OR ref = (SELECT 'lote:' || lote FROM "
                                             "exercicios WHERE id = ? AND lote IS NOT NULL)",
                                             (f"ex:{opcoes[escolha]}", opcoes[escolha]))
                                conn.execute("DELETE FROM exercicios WHERE id = ?", (opcoes[escolha],))
                                conn.commit()
                                ainda = conn.execute("SELECT 1 FROM exercicios WHERE id = ?", (opcoes[escolha],)).fetchone()
                                avisar("Registro apagado." if not ainda else "O registro NÃO foi apagado. Tente de novo.",
                                       "success" if not ainda else "error")
                            except Exception as e:
                                avisar(f"NÃO foi apagado. Erro: {e}", "error")
                            st.rerun()

# =============================================================================
# MENU: REDAÇÕES (notas pelos critérios do edital CBMPE 002/2026 – cargo de Oficial)
# =============================================================================
def _pg_redacoes():
    import altair as alt
    st.header("✍️ Redações")

    ASPECTOS, NOTA_MIN = ASPECTOS_RED, NOTA_MIN_RED
    LINHAS_MIN, LINHAS_MAX = LINHAS_MIN_RED, LINHAS_MAX_RED
    AZUL, VERMELHO = "#256abf", "#d03b3b"

    with st.expander("📌 Regras do edital (item 12) – toque para ver", expanded=False):
        st.markdown(
            "- **Total: 30 pontos.** Abaixo de **9** = eliminado.\n"
            "- Aspectos: tema/argumentação **8** · coesão/coerência **8** · estrutura **7** · gramática **7**.\n"
            "- **15 a 20 linhas.** O que passar de 20 é desconsiderado; fora dos limites perde pontos.\n"
            "- **Nota zero:** fuga ao tema, tipologia errada, desestruturação acentuada, letra ilegível, "
            "lápis ou tinta que não seja azul/preta, identificação de qualquer tipo.")

    # ---------------- registrar ----------------
    _props = banco_propostas()["propostas"]
    _tema_padrao = ""
    if _props:
        st.subheader("📚 Banco de propostas (modelo AOCP)")
        _feitas = propostas_feitas(conn)
        st.caption(f"{len(_feitas)} de {len(_props)} já feitas. Nos dias de redação, o bloco do cronograma já mostra a próxima. "
                   "Quando acabar, peça mais ao Claude.")
        _rotulo = {p["id"]: f"{'✅' if p['id'] in _feitas else ('🗂️' if p['tipo'] == 'real' else '🆕')} {p['id']:02d} · {p['tema']}"
                   for p in _props}
        _sel = st.selectbox("Ver uma proposta", [p["id"] for p in _props], format_func=lambda i: _rotulo[i], key="banco_sel")
        _p = next(p for p in _props if p["id"] == _sel)
        with st.expander("Abrir esta proposta", expanded=False):
            mostrar_proposta(_p, f"banco_{_sel}")
        _tema_padrao = _p["tema"]
        st.caption("🗂️ = tema real de prova da AOCP · 🆕 = inédita no modelo da banca · ✅ = já registrada em ✍️ Redações. "
                   "Ao registrar uma redação, o tema escolhido acima já vem preenchido.")

    st.subheader("➕ Registrar uma redação corrigida")
    form_registrar_redacao(conn, "menu", _tema_padrao)

    # ---------------- evolução ----------------
    df_red = pd.read_sql_query("SELECT * FROM redacoes ORDER BY data, id", conn)
    if df_red.empty:
        st.info("Nenhuma redação registrada ainda. Depois que eu corrigir a primeira, lance as notas aqui.")
    else:
        df_red["data_dt"] = pd.to_datetime(df_red["data"])
        df_red["n"] = range(1, len(df_red) + 1)
        ultima = df_red.iloc[-1]
        ult3 = df_red.tail(3)

        st.subheader("📈 Como estou?")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Redações", len(df_red))
        anterior = df_red.iloc[-2]["total"] if len(df_red) > 1 else None
        m2.metric("Última nota", f"{ultima['total']:g}/30",
                  None if anterior is None else f"{ultima['total'] - anterior:+g} vs. anterior")
        m3.metric("Média das 3 últimas", f"{ult3['total'].mean():.1f}/30")
        m4.metric("Melhor nota", f"{df_red['total'].max():g}/30")

        if ultima["total"] < NOTA_MIN:
            st.error(f"🔴 A última redação ficou abaixo de {NOTA_MIN:g}: na prova, isso elimina.")
        if not (LINHAS_MIN <= int(ultima["linhas"]) <= LINHAS_MAX):
            st.warning(f"⚠️ A última redação teve {int(ultima['linhas'])} linhas. O edital exige de 15 a 20.")

        # aspecto mais fraco nas 3 últimas (em % do máximo de cada um, para comparar de forma justa)
        pct = {nome: 100 * ult3[ch].mean() / mx for ch, nome, mx in ASPECTOS}
        mais_fraco = min(pct, key=pct.get)
        janela = "na última redação" if len(ult3) == 1 else f"média das {len(ult3)} últimas"
        st.info(f"🎯 Ponto a atacar agora ({janela}): **{mais_fraco}**, "
                f"com {pct[mais_fraco]:.0f}% do máximo.")

        base = alt.Chart(df_red).encode(
            x=alt.X("n:O", title="redação nº", axis=alt.Axis(labelAngle=0)))
        linha = base.mark_line(color=AZUL, strokeWidth=2,
                               point=alt.OverlayMarkDef(size=70, filled=True, color=AZUL)).encode(
            y=alt.Y("total:Q", title="nota (0 a 30)", scale=alt.Scale(domain=[0, 30])),
            tooltip=[alt.Tooltip("n:O", title="nº"), alt.Tooltip("data_dt:T", title="data", format="%d/%m/%Y"),
                     alt.Tooltip("tema:N", title="tema"), alt.Tooltip("total:Q", title="nota")])
        corte = alt.Chart(pd.DataFrame({"y": [NOTA_MIN]})).mark_rule(color=VERMELHO, strokeDash=[4, 3]).encode(y="y:Q")
        st.altair_chart((linha + corte).properties(height=220), use_container_width=True)
        st.caption("Linha azul = nota total de cada redação. Tracejado vermelho = 9 pontos (abaixo disso, eliminado).")

        longo = []
        for ch, nome, mx in ASPECTOS:
            for r in df_red.itertuples():
                longo.append({"n": r.n, "aspecto": nome.split(" (")[0], "pct": round(100 * getattr(r, ch) / mx)})
        df_l = pd.DataFrame(longo)
        asp = alt.Chart(df_l).mark_line(point=True).encode(
            x=alt.X("n:O", title="redação nº", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("pct:Q", title="% do máximo do aspecto", scale=alt.Scale(domain=[0, 100])),
            color=alt.Color("aspecto:N", legend=alt.Legend(orient="bottom", columns=1, title=None)),
            tooltip=["n:O", "aspecto:N", alt.Tooltip("pct:Q", title="% do máximo")])
        st.altair_chart(asp.properties(height=260), use_container_width=True)
        st.caption("Cada aspecto em % do seu máximo (8, 8, 7 e 7), para comparar qual está pior.")

        # ---------------- histórico ----------------
        st.subheader("📚 Histórico")
        tab = df_red.sort_values("id", ascending=False)
        mostrar = pd.DataFrame({
            "Nº": tab["n"], "Data": tab["data_dt"].dt.strftime("%d/%m/%Y"), "Tema": tab["tema"],
            "Linhas": tab["linhas"], "Tema/arg. (8)": tab["a1"], "Coesão (8)": tab["a2"],
            "Estrutura (7)": tab["a3"], "Gramática (7)": tab["a4"], "Total (30)": tab["total"],
            "Zero?": tab["motivo_zero"].fillna("")})
        st.dataframe(mostrar, hide_index=True, use_container_width=True)

        opcoes = {f"Nº {r.n} · {r.data_dt:%d/%m/%Y} · {r.tema[:50]} · {r.total:g}/30": int(r.id)
                  for r in tab.itertuples()}
        with st.expander("💬 Ver o comentário de correção de uma redação"):
            esc = st.selectbox("Redação", list(opcoes.keys()), key="red_ver_sel")
            txt = df_red.loc[df_red["id"] == opcoes[esc], "comentario"].iloc[0]
            st.markdown(txt if txt else "_Sem comentário salvo._")
        with st.expander("🗑️ Apagar uma redação lançada errado"):
            esc2 = st.selectbox("Redação", list(opcoes.keys()), key="red_apagar_sel")
            if st.button("Apagar esta redação", key="red_apagar_btn"):
                try:
                    conn.execute("DELETE FROM redacoes WHERE id = ?", (opcoes[esc2],))
                    conn.commit()
                    ainda = conn.execute("SELECT 1 FROM redacoes WHERE id = ?", (opcoes[esc2],)).fetchone()
                    avisar("Redação apagada." if not ainda else "A redação NÃO foi apagada. Tente de novo.",
                           "success" if not ainda else "error")
                except Exception as e:
                    avisar(f"NÃO foi apagada. Erro: {e}", "error")
                st.rerun()

# =============================================================================
# MENU 4: DASHBOARD DE EVOLUÇÃO
# =============================================================================
def _pg_evolucao():
    import altair as alt
    st.subheader("📈 Evolução")

    # Cores: status (crítico/fraco/forte) só para o que pede atenção; azul para quantidade; cinza para o resto
    AZUL, AZUL_ESCURO, CINZA, CINZA_CLARO = "#256abf", "#104281", "#9aa0a6", "#e3e5e8"

    def faixa(pct, n):
        if pct is None or n < 10:
            return "⚪ pouco dado"
        return "🔴 crítico" if pct < 50 else ("🟡 fraco" if pct < 75 else "🟢 forte")

    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    if df_metas.empty:
        st.warning("Nenhum objetivo ativo. Carregue o cronograma em ⚙️ Gerenciador → 📅 Cronogramas.")
    else:
        meta_nome = escolher_objetivo(df_metas['nome'].tolist(), "Objetivo:", "obj_dash")
        m_id = int(df_metas[df_metas['nome'] == meta_nome]['id'].values[0])
        hoje = hoje_local()
        inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{m_id}", CRONO_INICIO.isoformat()))

        # Peso de cada matéria na prova e data da prova (do edital salvo; o CFO já vem definido)
        QUESTOES_CFO = {"Língua Portuguesa": 5, "Língua Estrangeira": 5, "Informática": 5, "Estatística": 5,
                        "Matemática": 5, "Física": 5, "Química": 5, "Biologia": 5, "Direito Constitucional": 8,
                        "Direito Administrativo": 7, "Legislação dos Militares de PE": 10, "Direito Penal Militar": 5}
        pesos_prova, data_prova = {}, None
        r_ed = conn.execute("SELECT conteudo FROM editais WHERE nome = ?", (meta_nome,)).fetchone()
        if r_ed:
            try:
                import json as _jd
                ed = _jd.loads(r_ed[0])
                pesos_prova = {m['nome']: float(m.get('questoes') or m.get('pontos') or 0) for m in ed.get('materias', [])
                               if m.get('tipo') != 'redacao'}
                data_prova = datetime.date.fromisoformat(ed.get('data_prova'))
            except Exception:
                pass
        if meta_nome == CRONO_META_NOME:
            pesos_prova, data_prova = QUESTOES_CFO, datetime.date(2027, 2, 28)
        SEM_QUESTOES = {"Redação", "Revisão", "Simulados"}

        # Metas (editáveis no fim da página)
        meta_h = float(get_config("meta_horas_semana", "20"))
        meta_q = int(float(get_config("meta_questoes_semana", "100")))

        # ---------------- dados ----------------
        ex = pd.read_sql_query("""SELECT e.data, e.acertos, e.erros, m.nome AS materia, t.nome AS topico
                                  FROM exercicios e JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                                  WHERE m.meta_id = ?""", conn, params=(m_id,))
        ex['data'] = pd.to_datetime(ex['data']).dt.date
        ex['assunto'] = ex['topico'].apply(limpar_nome_topico)
        ex['total'] = ex['acertos'] + ex['erros']
        ses = pd.read_sql_query("""SELECT s.data, s.minutos, m.nome AS materia FROM sessoes s
                                   JOIN topicos t ON s.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                                   WHERE m.meta_id = ?""", conn, params=(m_id,))
        ses['data'] = pd.to_datetime(ses['data']).dt.date
        bl = pd.read_sql_query("""SELECT t.semana, t.dia, t.status, COALESCE(t.minutos_planejados, 0) AS prev,
                                         COALESCE(t.minutos_estudados, 0) AS feito, m.nome AS materia
                                  FROM topicos t JOIN materias m ON t.materia_id = m.id
                                  WHERE m.meta_id = ? AND t.semana IS NOT NULL""", conn, params=(m_id,))
        escalas = set(ler_escalas(m_id))

        # posição de hoje no cronograma (índice de dia útil)
        dias_desde = (hoje - inicio).days
        idx_hoje = dias_desde  # NOVO (01/11/2026): índice = dias corridos desde o início
        bl['idx'] = (bl['semana'] - 1) * 7 + bl['dia']
        vencidos = bl[bl['idx'] < idx_hoje]
        atrasados = vencidos[vencidos['status'] != 'Concluído']

        min_dia_14 = ses.groupby('data')['minutos'].sum().to_dict() if not ses.empty else {}
        seg = hoje - datetime.timedelta(days=hoje.weekday())
        min_semana = int(ses[ses['data'] >= seg]['minutos'].sum()) if not ses.empty else 0
        esc_semana = sum(1 for d in escalas if seg <= datetime.date.fromisoformat(d) < seg + datetime.timedelta(days=5))
        meta_semana_h = max(0.0, meta_h * (5 - esc_semana) / 5)
        dias_uteis_passados = min(hoje.weekday() + 1, 5)
        cfg_esc_dash = ler_escala(m_id)
        if cfg_esc_dash["ativa"]:  # NOVO (01/11/2026): a meta da semana vem da escala (seg a dom)
            _desde = cfg_esc_dash.get("desde") or seg.isoformat()
            def _meta_dia(d):  # antes de ligar a escala, vale a meta antiga (seg a sex)
                if d.isoformat() >= _desde:
                    return minutos_do_dia(cfg_esc_dash, d)
                return 0 if d.weekday() > 4 or d.isoformat() in escalas else meta_h * 60 / 5
            esc_semana = 0
            meta_semana_h = sum(_meta_dia(seg + datetime.timedelta(days=k)) for k in range(7)) / 60
            _ate_hoje_h = sum(_meta_dia(seg + datetime.timedelta(days=k)) for k in range(hoje.weekday() + 1)) / 60

        def acerto(df):
            t = int(df['total'].sum()) if not df.empty else 0
            return (round(100 * df['acertos'].sum() / t) if t else None), t
        p14, n14 = acerto(ex[ex['data'] > hoje - datetime.timedelta(days=14)])
        p28, n28 = acerto(ex[(ex['data'] <= hoje - datetime.timedelta(days=14)) & (ex['data'] > hoje - datetime.timedelta(days=28))])

        # ---------------- 1. alertas ----------------
        alertas = []
        if len(atrasados):
            alertas.append(("warning", f"**{len(atrasados)} bloco(s) atrasado(s)** até ontem. " + ("Com a escala ligada, o app redistribui sozinho ao abrir a rotina."
                                       if cfg_esc_dash["ativa"] else "Reponha no fim de semana (lista em 🗓️ Cronograma).")))
        esperado = meta_semana_h * min(dias_uteis_passados, 5) / 5
        if cfg_esc_dash["ativa"]:
            esperado = _ate_hoje_h
        if (hoje.weekday() < 5 or cfg_esc_dash["ativa"]) and esperado > 0 and min_semana / 60 < 0.7 * esperado:
            alertas.append(("warning", f"**Horas abaixo do ritmo:** {min_semana / 60:.1f} h nesta semana; "
                                       f"o esperado até hoje era {esperado:.1f} h."))
        if not ex.empty:
            ult = max(ex['data'])
            if (hoje - ult).days >= 3:
                alertas.append(("warning", f"**Nenhuma questão registrada há {(hoje - ult).days} dias.**"))
        por_mat = []
        for mat, g in ex[~ex['materia'].isin(SEM_QUESTOES)].groupby('materia'):
            p, n = acerto(g)
            pa, na = acerto(g[g['data'] > hoje - datetime.timedelta(days=14)])
            pb, nb = acerto(g[(g['data'] <= hoje - datetime.timedelta(days=14)) & (g['data'] > hoje - datetime.timedelta(days=28))])
            por_mat.append((mat, p, n))
            if n >= 10 and p < 50:
                alertas.append(("error", f"**{mat} está crítica:** {p}% de acerto em {n} questões."))
            if na >= 5 and nb >= 5 and pa <= pb - 10:
                alertas.append(("warning", f"**{mat} caiu:** {pb}% → {pa}% nos últimos 14 dias."))
        if alertas:
            for tipo, txt in alertas[:5]:
                getattr(st, tipo)(txt)
        else:
            st.success("Nada pedindo atenção agora. Continue no ritmo.")

        # ---------------- 2. cartões ----------------
        c1, c2 = st.columns(2)
        c3, c4 = st.columns(2)
        horas_14 = [round(min_dia_14.get(hoje - datetime.timedelta(days=i), 0) / 60, 1) for i in range(13, -1, -1)]
        acerto_sem = []
        if not ex.empty:
            for _, g in ex.assign(sem=ex['data'].apply(lambda d: d - datetime.timedelta(days=d.weekday()))).groupby('sem'):
                acerto_sem.append(round(100 * g['acertos'].sum() / max(1, g['total'].sum())))
        c1.metric("Ritmo do cronograma", "Em dia" if not len(atrasados) else f"{len(atrasados)} atrasado(s)",
                  f"{int((vencidos['status'] == 'Concluído').sum())} de {len(vencidos)} blocos até ontem",
                  delta_color="off", delta_arrow="off", border=True)
        c2.metric("Horas nesta semana", f"{min_semana / 60:.1f} h", f"meta {meta_semana_h:.0f} h"
                  + (f" ({esc_semana} dia(s) de escala)" if esc_semana else ""), delta_color="off", delta_arrow="off",
                  border=True, chart_data=horas_14, chart_type="bar", help="Minigráfico: horas por dia nos últimos 14 dias.")
        c3.metric("Acerto (últimos 14 dias)", f"{p14}%" if p14 is not None else "–",
                  (f"{p14 - p28:+d} pontos vs 14 dias antes" if (p14 is not None and p28 is not None) else f"{n14} questões"),
                  delta_color="normal" if (p14 is not None and p28 is not None) else "off",
                  delta_arrow="auto" if (p14 is not None and p28 is not None) else "off", border=True,
                  chart_data=acerto_sem[-8:] or None, help="Minigráfico: % de acerto semana a semana.")
        if data_prova:
            c4.metric("Dias até a prova", (data_prova - hoje).days, f"{data_prova:%d/%m/%Y}",
                      delta_color="off", delta_arrow="off", border=True)

        # bullet graph das horas da semana: faixas cinza (ruim/regular/bom), barra azul, traço na meta
        if meta_semana_h > 0:
            topo = max(meta_semana_h * 1.2, min_semana / 60)
            faixas_df = pd.DataFrame({"ini": [0, meta_semana_h * 0.5, meta_semana_h * 0.8],
                                      "fim": [meta_semana_h * 0.5, meta_semana_h * 0.8, topo],
                                      "faixa": ["abaixo de 50%", "50% a 80%", "80% ou mais"]})
            base = alt.Chart(faixas_df).mark_bar(height=26).encode(
                x=alt.X("ini:Q", title="horas nesta semana", scale=alt.Scale(domain=[0, topo])), x2="fim:Q",
                color=alt.Color("faixa:N", scale=alt.Scale(domain=["abaixo de 50%", "50% a 80%", "80% ou mais"],
                                                           range=["#c9ccd1", "#dcdfe3", "#eceef0"]), legend=None),
                tooltip=["faixa"])
            barra = alt.Chart(pd.DataFrame({"h": [min_semana / 60]})).mark_bar(height=10, color=AZUL).encode(
                x="h:Q", tooltip=[alt.Tooltip("h:Q", title="estudadas (h)", format=".1f")])
            alvo = alt.Chart(pd.DataFrame({"m": [meta_semana_h]})).mark_tick(color="#202124", thickness=3, size=30).encode(
                x="m:Q", tooltip=[alt.Tooltip("m:Q", title="meta (h)", format=".0f")])
            st.altair_chart((base + barra + alvo).properties(height=60), use_container_width=True)
            st.caption("Barra azul = horas estudadas · traço preto = meta da semana · faixas: abaixo de 50%, 50 a 80% e 80% ou mais da meta.")

        # ---------------- 3. calendário de constância ----------------
        st.subheader("📅 Constância")
        ini_cal = max(inicio, hoje - datetime.timedelta(weeks=12))
        ini_cal -= datetime.timedelta(days=ini_cal.weekday())
        dias = [ini_cal + datetime.timedelta(days=i) for i in range((hoje - ini_cal).days + 1)]
        min_dia = ses.groupby('data')['minutos'].sum().to_dict() if not ses.empty else {}
        q_dia = ex.groupby('data')['total'].sum().to_dict() if not ex.empty else {}
        nomes_dia = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
        cal = pd.DataFrame([{
            "data": d.strftime("%d/%m"), "semana": d - datetime.timedelta(days=d.weekday()),
            "dia": nomes_dia[d.weekday()], "minutos": int(min_dia.get(d, 0)), "questoes": int(q_dia.get(d, 0)),
            "tipo": "Escala" if (d.isoformat() in escalas or (cfg_esc_dash["ativa"] and minutos_do_dia(cfg_esc_dash, d) == 0
                                                              and d.isoformat() >= (cfg_esc_dash.get("desde") or "9999"))) else ("Estudou" if min_dia.get(d, 0) > 0 or q_dia.get(d, 0) > 0
                                                             else "Sem registro")} for d in dias])
        # grade de quadrados (HTML simples: fica igual no celular e no computador)
        def cor_dia(row):
            if row['tipo'] == "Escala":
                return "#5f6368"
            if row['tipo'] == "Sem registro":
                return CINZA_CLARO
            t = min(1.0, max(row['minutos'], 30) / 240)
            c0, c1_ = (0xb7, 0xd3, 0xf6), (0x10, 0x42, 0x81)
            return "#%02x%02x%02x" % tuple(int(c0[i] + (c1_[i] - c0[i]) * t) for i in range(3))
        cal['cor'] = cal.apply(cor_dia, axis=1)
        semanas = sorted(cal['semana'].unique())
        celula = "width:20px;height:20px;border-radius:4px;margin:2px;display:inline-block"
        html = ['<div style="overflow-x:auto"><table style="border-collapse:collapse">']
        for nd in nomes_dia:
            html.append(f'<tr><td style="font-size:11px;color:#6b7280;padding-right:6px">{nd}</td>')
            for sm in semanas:
                r = cal[(cal['semana'] == sm) & (cal['dia'] == nd)]
                if r.empty:
                    html.append(f'<td><span style="{celula}"></span></td>')
                else:
                    r = r.iloc[0]
                    dica = f"{r['data']}: {r['tipo'].lower()}, {r['minutos']} min, {r['questoes']} questões"
                    html.append(f'<td><span title="{dica}" style="{celula};background:{r["cor"]}"></span></td>')
            html.append("</tr>")
        html.append('<tr><td></td>' + "".join(
            f'<td style="font-size:10px;color:#6b7280;text-align:center">{sm:%d/%m}</td>' if i % 2 == 0 else "<td></td>"
            for i, sm in enumerate(semanas)) + "</tr></table></div>")
        legenda = (f'<div style="font-size:12px;color:#6b7280;margin-top:4px">'
                   f'<span style="{celula};background:{CINZA_CLARO};vertical-align:middle"></span> sem registro &nbsp; '
                   f'<span style="{celula};background:#b7d3f6;vertical-align:middle"></span> pouco &nbsp; '
                   f'<span style="{celula};background:{AZUL_ESCURO};vertical-align:middle"></span> 4 h ou mais &nbsp; '
                   f'<span style="{celula};background:#5f6368;vertical-align:middle"></span> escala</div>')
        st.markdown("".join(html) + legenda, unsafe_allow_html=True)
        dias_uteis = [d for d in dias if d.weekday() < 5 and d <= hoje and d >= inicio and d.isoformat() not in escalas]
        if cfg_esc_dash["ativa"]:  # com escala: contam os dias com meta (o antes da escala segue seg a sex)
            _ini_esc = datetime.date.fromisoformat(cfg_esc_dash.get("desde") or hoje.isoformat())
            dias_uteis = [d for d in dias if d >= inicio and d <= hoje and d.isoformat() not in escalas and
                          ((d >= _ini_esc and minutos_do_dia(cfg_esc_dash, d) > 0) or (d < _ini_esc and d.weekday() < 5))]
        dias_ok = sum(1 for d in dias_uteis if min_dia.get(d, 0) > 0 or q_dia.get(d, 0) > 0)
        st.caption(f"Quanto mais escuro, mais tempo estudado. Dias úteis com estudo registrado: **{dias_ok} de {len(dias_uteis)}** "
                   f"(dias de escala não contam).")

        # ---------------- 4. evolução ----------------
        st.subheader("📈 Estou evoluindo?")
        if ex.empty:
            st.info("Registre questões em 📝 Questões para ver a sua evolução semana a semana.")
        else:
            ex['semana'] = pd.to_datetime(ex['data'].apply(lambda d: d - datetime.timedelta(days=d.weekday())))
            ev = ex.groupby('semana').agg(acertos=('acertos', 'sum'), total=('total', 'sum')).reset_index()
            ev['acerto'] = (100 * ev['acertos'] / ev['total']).round(0)
            bandas = pd.DataFrame({"de": [0, 50, 75], "ate": [50, 75, 100], "faixa": ["crítico", "fraco", "forte"]})
            fundo = alt.Chart(bandas).mark_rect(opacity=0.5).encode(
                y=alt.Y("de:Q", scale=alt.Scale(domain=[0, 100]), title="% de acerto"), y2="ate:Q",
                color=alt.Color("faixa:N", scale=alt.Scale(domain=["crítico", "fraco", "forte"], range=["#e6e7ea", "#f1f2f4", "#fafafa"]),
                                legend=None))
            rotulos = alt.Chart(bandas).mark_text(align="left", dx=4, dy=10, color="#6b7280", fontSize=11).encode(
                y="ate:Q", text="faixa:N", x=alt.value(0))
            linha = alt.Chart(ev).mark_line(color=AZUL, strokeWidth=2, point=alt.OverlayMarkDef(size=70, filled=True, color=AZUL)).encode(
                x=alt.X("semana:T", title=None, axis=alt.Axis(format="%d/%m", tickCount="week")),
                y=alt.Y("acerto:Q", scale=alt.Scale(domain=[0, 100])),
                tooltip=[alt.Tooltip("semana:T", title="semana de", format="%d/%m"), alt.Tooltip("acerto:Q", title="% acerto"),
                         alt.Tooltip("total:Q", title="questões")])
            st.altair_chart((fundo + rotulos + linha).properties(height=220), use_container_width=True)
            qs = alt.Chart(ev).mark_bar(color=CINZA, cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=22).encode(
                x=alt.X("semana:T", title=None, axis=alt.Axis(format="%d/%m", tickCount="week")),
                y=alt.Y("total:Q", title="questões na semana"),
                tooltip=[alt.Tooltip("semana:T", title="semana de", format="%d/%m"), alt.Tooltip("total:Q", title="questões")])
            meta_linha = alt.Chart(pd.DataFrame({"q": [meta_q]})).mark_rule(color="#202124", strokeDash=[4, 3]).encode(y="q:Q")
            st.altair_chart((qs + meta_linha).properties(height=160), use_container_width=True)
            st.caption(f"Linha azul = seu % de acerto por semana (faixas: crítico < 50%, fraco 50–75%, forte > 75%). "
                       f"Barras = questões feitas por semana; tracejado = meta de {meta_q}.")

        # ---------------- 5. matérias ----------------
        st.subheader("📚 Matérias – da que mais precisa de atenção para a que menos")
        linhas = []
        for mat in sorted(set(bl['materia']) - SEM_QUESTOES):
            g = ex[ex['materia'] == mat]
            p, n = acerto(g)
            semanal = []
            if not g.empty:
                gs = g.assign(sem=g['data'].apply(lambda d: d - datetime.timedelta(days=d.weekday()))).groupby('sem')
                semanal = [round(100 * x['acertos'].sum() / x['total'].sum()) for _, x in gs][-8:]
            bm = bl[bl['materia'] == mat]
            prev_ate = bm[bm['idx'] < idx_hoje]['prev'].sum()
            linhas.append({"Situação": faixa(p, n), "Matéria": mat, "Acerto": p,
                           "Tendência": semanal, "Questões": n,
                           "Horas": round(bm['feito'].sum() / 60, 1), "Previsto até hoje (h)": round(prev_ate / 60, 1),
                           "Na prova": int(pesos_prova.get(mat, 0)) or None, "_ord": p if p is not None else 999})
        tab = pd.DataFrame(linhas).sort_values(["_ord", "Na prova"], ascending=[True, False]).drop(columns="_ord")
        tab = tab[["Situação", "Matéria", "Acerto", "Questões", "Tendência", "Horas", "Previsto até hoje (h)", "Na prova"]]
        st.dataframe(tab, hide_index=True, use_container_width=True, column_config={
            "Acerto": st.column_config.ProgressColumn("Acerto (%)", min_value=0, max_value=100, format="%d%%", color=AZUL),
            "Tendência": st.column_config.LineChartColumn("Tendência (semanas)", y_min=0, y_max=100),
            "Horas": st.column_config.NumberColumn("Horas estudadas", format="%.1f"),
            "Na prova": st.column_config.NumberColumn("Questões na prova")})
        st.caption("⚪ pouco dado = menos de 10 questões registradas (ainda não dá para concluir). "
                   "🔴 abaixo de 50% · 🟡 de 50% a 75% · 🟢 acima de 75% (mesmos cortes do QConcursos).")

        # ---------------- 6. mapa de dificuldades e facilidades ----------------
        st.subheader("🎯 Mapa de dificuldades e facilidades")
        if ex.empty:
            st.info("Aparece quando houver questões registradas.")
        else:
            ass = ex.groupby(['materia', 'assunto']).agg(acertos=('acertos', 'sum'), total=('total', 'sum')).reset_index()
            ass = ass[ass['total'] >= 5]
            if ass.empty:
                st.info("Registre pelo menos 5 questões em um assunto para ele entrar no mapa.")
            else:
                ass['Acerto'] = (100 * ass['acertos'] / ass['total']).round(0).astype(int)
                ass = ass.rename(columns={'materia': 'Matéria', 'assunto': 'Assunto', 'total': 'Questões'})
                cfg = {"Acerto": st.column_config.ProgressColumn("Acerto (%)", min_value=0, max_value=100, format="%d%%", color=AZUL)}
                st.markdown("**🔻 Revisar primeiro (menor acerto)**")
                st.dataframe(ass.sort_values('Acerto').head(5)[['Assunto', 'Acerto', 'Questões', 'Matéria']],
                             hide_index=True, use_container_width=True, column_config=cfg)
                st.markdown("**🔺 Já firmes (maior acerto)**")
                st.dataframe(ass.sort_values('Acerto', ascending=False).head(5)[['Assunto', 'Acerto', 'Questões', 'Matéria']],
                             hide_index=True, use_container_width=True, column_config=cfg)

        # ---------------- 7. onde você perde mais pontos ----------------
        if pesos_prova:
            st.subheader("💸 Onde você perde mais pontos na prova")
            risco = [{"Matéria": m, "Perdidas": round((100 - p) / 100 * pesos_prova[m], 1), "acerto": p, "n": n}
                     for m, p, n in por_mat if m in pesos_prova and n >= 5]
            if not risco:
                st.info("Aparece quando houver pelo menos 5 questões registradas numa matéria.")
            else:
                dr = pd.DataFrame(risco).sort_values("Perdidas", ascending=False)
                ch = alt.Chart(dr).mark_bar(color=AZUL, cornerRadiusTopRight=4, cornerRadiusBottomRight=4, height=18).encode(
                    x=alt.X("Perdidas:Q", title="questões que você perderia na prova, no seu acerto atual"),
                    y=alt.Y("Matéria:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)),
                    tooltip=["Matéria", alt.Tooltip("Perdidas:Q", title="questões perdidas"),
                             alt.Tooltip("acerto:Q", title="% acerto"), alt.Tooltip("n:Q", title="questões feitas")])
                txt = ch.mark_text(align="left", dx=4, color="#3c4043").encode(text=alt.Text("Perdidas:Q", format=".1f"))
                st.altair_chart((ch + txt).properties(height=max(120, 34 * len(dr))), use_container_width=True)
                sem_dado = [m for m in pesos_prova if m not in set(dr['Matéria'])]
                st.caption("Cálculo: (100% − seu acerto) × questões da matéria no edital. O topo da lista é onde "
                           "estudar rende mais pontos. Sem dados ainda: " + (", ".join(sem_dado) if sem_dado else "nenhuma") + ".")

        # ---------------- metas ----------------
        with st.expander("⚙️ Ajustar minhas metas"):
            nh = st.number_input("Meta de horas por semana", min_value=1.0, max_value=80.0, value=meta_h, step=1.0)
            nq = st.number_input("Meta de questões por semana", min_value=0, max_value=1000, value=meta_q, step=10)
            if st.button("💾 Salvar metas"):
                set_config("meta_horas_semana", nh)
                set_config("meta_questoes_semana", nq)
                ok_h = float(get_config("meta_horas_semana", "0")) == float(nh)
                avisar(f"Metas salvas: {nh:.0f} h e {nq} questões por semana." if ok_h else "As metas NÃO foram salvas. Tente de novo.",
                       "success" if ok_h else "error")
                st.rerun()

# =============================================================================
# MENU: ANÁLISE E AJUSTE
# =============================================================================
def _pg_analise():
    import altair as alt
    st.subheader("🧠 Prioridades e ajuste")
    _opcoes_an = {}
    for _mid, _mnome in conn.execute("SELECT id, nome FROM metas WHERE ativa = 1 ORDER BY id").fetchall():
        _cfg = config_prova(conn, _mid)
        if _cfg and meta_tem_cronograma(_mid, conn):
            _opcoes_an[_mnome] = (int(_mid), _cfg)
    if not _opcoes_an:
        st.info("A análise aparece quando você tiver um cronograma gerado a partir de um edital salvo no app "
                "(em ⚙️ Gerenciador → 🧭 Planejar concurso novo → 🚀 Gerar e salvar cronograma). Ela usa o peso de cada matéria na prova.")
    else:
        _esc = escolher_objetivo(list(_opcoes_an.keys()), "Objetivo:", "obj_analise")
        meta_an, cfg_an = _opcoes_an[_esc]
        TOTAL_Q = int(sum(cfg_an["questoes"].values()))
        N_MAT = len(cfg_an["questoes"])
        df = analise_desempenho(conn, meta_an, cfg=cfg_an)
        ritmo = ritmo_cronograma(conn, meta_an)
        total_feitas = int(df["feitas"].sum())

        st.caption("🏁 Quando há simulados lançados, eles pesam 60% na estimativa de cada matéria (são o melhor termômetro "
                   "do dia da prova); as questões do dia a dia pesam 40%. Detalhes em 🏁 Simulados.")
        st.caption("Como funciona: o app cruza as questões que você registra (acertos e erros) com o peso de cada matéria "
                   f"na prova ({cfg_an['fonte']}: toda questão vale 1 ponto). Com poucas questões, a estatística engana; "
                   f"por isso o app só diz \"reforçar\" ou \"aliviar\" a partir de {MIN_QUESTOES_CONFIAVEL} questões numa matéria.")
        if cfg_an.get("estimado"):
            st.caption("⚠️ " + cfg_an["estimado"])

        # ---------------- 1. ritmo ----------------
        st.subheader("⏱️ Ritmo do cronograma")
        if ritmo["atrasados"] == 0:
            st.success("✅ Em dia: nenhum bloco atrasado." + (f" Você está {ritmo['adiantados']} bloco(s) adiantado." if ritmo["adiantados"] else ""))
        else:
            dias = ritmo["minutos_atrasados"] / MINUTOS_DIA
            (st.warning if dias < 3 else st.error)(
                f"{ritmo['atrasados']} bloco(s) atrasado(s), cerca de {ritmo['minutos_atrasados'] / 60:.1f} h "
                f"(≈ {dias:.1f} dia(s) de estudo). "
                + ("Dá para recuperar com um sábado ou estendendo alguns dias." if dias < 3 else
                   f"Use {onde_reorganizar(meta_an)} para reorganizar a partir de hoje."))

        # ---------------- 2. nota projetada ----------------
        st.subheader("🎯 Nota projetada na prova objetiva")
        com_dados = int((df["feitas"] >= 10).sum())
        nota = df["pontos"].sum()
        c1, c2, c3 = st.columns(3)
        c1.metric("Nota projetada", f"{nota:.0f} / {TOTAL_Q}")
        c2.metric("Questões registradas", total_feitas)
        c3.metric("Matérias com dados", f"{com_dados} / {N_MAT}")
        if cfg_an.get("regra_texto"):
            st.caption(f"Regra do edital: {cfg_an['regra_texto']}.")
        if cfg_an.get("min_total") and com_dados > 0:
            if nota < cfg_an["min_total"]:
                st.error(f"🔴 Projeção abaixo do mínimo de {cfg_an['min_total']:.0f} pontos: isso ELIMINA.")
            elif nota < cfg_an["min_total"] * 1.15:
                st.warning(f"🟡 Projeção perto do mínimo de {cfg_an['min_total']:.0f} pontos. Atenção.")
        if com_dados < N_MAT:
            st.caption("Matérias com menos de 10 questões registradas entram na conta perto de 50% (neutro). "
                       "A projeção fica mais confiável à medida que você registra questões.")
        for bloco, materias in cfg_an["blocos"].items():
            sub = df[df["materia"].isin(materias)]
            q = int(sub["questoes_prova"].sum())
            pts = sub["pontos"].sum()
            pct = pts / q if q else 0
            dados = int((sub["feitas"] >= 10).sum())
            texto = f"**{bloco}** ({', '.join(materias)}): {pts:.1f} de {q} ({pct:.0%})"
            corte = cfg_an.get("min_bloco_pct")
            if dados == 0:
                st.write(f"⚪ {texto} · sem dados ainda")
            elif corte and pct < corte:
                st.error(f"🔴 {texto}: abaixo de {corte:.0%}, isso ELIMINA.")
            elif corte and pct < corte + 0.15:
                st.warning(f"🟡 {texto}: perto do corte de {corte:.0%}. Atenção.")
            else:
                st.write(f"🟢 {texto}" if pct >= 0.5 else f"🟡 {texto}")
        if cfg_an.get("zerar"):
            zerar = df[(df["feitas"] >= 10) & (df["pct"] < 0.2)]
            for _, r in zerar.iterrows():
                st.error(f"⚠️ {r['materia']}: {r['pct']:.0%} de acerto. Zerar uma matéria elimina.")

        # ---------------- 3. prioridade ----------------
        st.subheader("📌 Onde estudar mais (prioridade)")
        st.caption("Ordem pelos pontos que você ainda pode ganhar: questões da matéria na prova × quanto você erra hoje.")
        rank = (df.assign(_comecou=(df["feitas"] > 0) | (df["blocos_concluidos"] > 0))
                  .sort_values(["_comecou", "ganho"], ascending=[False, False]).reset_index(drop=True))
        tabela = pd.DataFrame({
            "Matéria": rank["materia"],
            "Questões na prova": rank["questoes_prova"],
            "Questões feitas": rank["feitas"],
            "Acerto": rank["pct"].apply(lambda v: "–" if v is None or pd.isna(v) else f"{v:.0%}"),
            "Últimos 14 dias": rank["pct_14d"].apply(lambda v: "–" if v is None or pd.isna(v) else f"{v:.0%}"),
            "Pontos em jogo": rank["ganho"].round(1),
            "Blocos feitos": rank["blocos_concluidos"].astype(str) + "/" + rank["blocos_total"].astype(str),
            "Situação": rank["situacao"]})
        st.dataframe(tabela, hide_index=True, use_container_width=True)

        graf = df[df["feitas"] > 0].assign(acerto=lambda d: (d["estimativa"] * 100).round(0))
        graf["faixa"] = graf["acerto"].apply(lambda v: "abaixo de 60%" if v < 60 else ("60% a 79%" if v < 80 else "80% ou mais"))
        barras = alt.Chart(graf).mark_bar(cornerRadiusEnd=3).encode(
            y=alt.Y("materia:N", sort="-x", title=None),
            x=alt.X("acerto:Q", title="acerto (%)", scale=alt.Scale(domain=[0, 100])),
            color=alt.Color("faixa:N", scale=alt.Scale(domain=["abaixo de 60%", "60% a 79%", "80% ou mais"],
                                                        range=["#d03b3b", "#fab219", "#0ca30c"]),
                            legend=alt.Legend(orient="bottom", title=None)),
            tooltip=["materia:N", alt.Tooltip("acerto:Q", format=".0f"), "feitas:Q"])
        regras = alt.Chart(pd.DataFrame({"x": [30, 60, 80]})).mark_rule(strokeDash=[4, 3], color="#6b7280").encode(x="x:Q")
        if graf.empty:
            st.caption("O gráfico aparece quando você registrar questões em 📝 Questões.")
        else:
            st.altair_chart((barras + regras).properties(height=max(120, 34 * len(graf))), use_container_width=True)
            st.caption(f"Barras: acerto de cada matéria (com menos de {MIN_QUESTOES_CONFIAVEL} questões, o valor é suavizado "
                       "em direção a 50%). Linhas: 30% (corte do edital), 60% e 80%.")

        # ---------------- 4. o que o app ajusta sozinho ----------------
        st.subheader("🔧 Ajustes automáticos")
        foco = foco_sugerido(conn, meta_an)
        if foco:
            st.info(f"🎯 Nos blocos de **Revisão / caderno de erros**, o foco sugerido agora é **{foco['materia']}** "
                    f"({foco['pct']:.0%} de acerto em {int(foco['feitas'])} questões; {foco['ganho']:.1f} pontos em jogo). "
                    "Essa sugestão aparece dentro do bloco em 📅 Hoje e muda sozinha conforme você registra questões.")
        else:
            st.info("Registre pelo menos 10 questões em alguma matéria para o app passar a sugerir o foco dos blocos de revisão.")

        if cfg_an["cfo"]:
            st.markdown("**Reta final:** redistribuir os dias de revisão geral pelas matérias que mais podem render pontos.")
        plano = planejar_reta_final(conn, meta_an, df) if cfg_an["cfo"] else []
        liberar = hoje_local() >= datetime.date(2027, 2, 1)
        confiaveis = int((df["feitas"] >= MIN_QUESTOES_CONFIAVEL).sum())
        if not plano:
            if cfg_an["cfo"]:
                st.caption("Não há blocos de revisão pendentes na reta final para redistribuir.")
        elif not liberar or confiaveis < 6:
            st.caption(f"Disponível a partir de 01/02/2027 e com pelo menos 6 matérias com {MIN_QUESTOES_CONFIAVEL}+ questões "
                       f"(hoje: {confiaveis}). Antes disso, o resultado mudaria muito de uma semana para outra.")
            with st.expander("Prévia (só para você ver; nada é alterado)"):
                st.dataframe(pd.DataFrame([{"Bloco": n.split(" · ", 1)[0], "Hoje": a, "Ficaria": b} for _, n, a, b in plano]),
                             hide_index=True, use_container_width=True)
        else:
            st.dataframe(pd.DataFrame([{"Bloco": n.split(" · ", 1)[0], "Hoje": a, "Vai para": b} for _, n, a, b in plano]),
                         hide_index=True, use_container_width=True)
            if st.checkbox("Confirmo a redistribuição da reta final", key="reta_conf") and st.button("🔧 Aplicar", key="reta_btn"):
                try:
                    n = aplicar_reta_final(conn, meta_an, plano)
                    avisar(f"Reta final ajustada: {n} bloco(s) de revisão redistribuídos pelo seu desempenho.")
                except Exception as e:
                    avisar(f"NÃO foi ajustado. Erro: {e}", "error")
                st.rerun()

        # NOVO (20/12/2026): pedir caderno direto dos assuntos mais fracos
        st.divider()
        st.subheader("🎯 Pedir caderno dos assuntos em que você mais erra")
        try:
            _pr = prioridades_revisao(conn, meta_an)
        except Exception:
            _pr = pd.DataFrame()
        _pr = _pr[(_pr["n"] > 0)] if not _pr.empty else _pr
        if _pr.empty:
            st.caption("Aparece quando houver questões registradas por assunto (cadernos em quiz, baterias ou simulados).")
        else:
            _top = _pr.head(10)
            _rot = [f"{r['materia']} – {r['assunto']} (domínio ≈ {r['dominio']:.0%})" if pd.notna(r["dominio"])
                    else f"{r['materia']} – {r['assunto']}" for _, r in _top.iterrows()]
            _i = st.selectbox("Assunto (os primeiros são os que mais precisam de reforço)", range(len(_rot)),
                              format_func=lambda k: _rot[k], key="pav_pr_sel")
            _r = _top.iloc[int(_i)]
            ui_pedido_avulso(conn, int(meta_an), _r["materia"], f"pr{int(_i)}", assuntos_padrao=[_r["assunto"]])


# =============================================================================
# MENU 5: GERENCIADOR
# =============================================================================
def _pg_gerenciador():
    
    _abas = ["🩺 Verificar dados", "📅 Cronogramas"] + (["👥 Usuários"] if _usuario() and _usuario()["admin"] else [])
    _tabs = st.tabs(_abas)
    t7, t6 = _tabs[0], _tabs[1]
    if len(_tabs) > 2:
        with _tabs[2]:
            st.subheader("👥 Usuários do app")
            st.caption("Só você (dono) vê esta aba. Cada usuário tem seus próprios dados; daqui você não vê o conteúdo de ninguém.")
            try:
                lista = _rpc("admin_listar", {"p_sessao": _usuario()["sessao"]}) or []
                def _dt(v):
                    try:
                        return pd.to_datetime(v).tz_convert("America/Recife").strftime("%d/%m/%Y %H:%M")
                    except Exception:
                        return "–"
                st.dataframe(pd.DataFrame([{"Usuário": u["usuario"], "Dono": "sim" if u["admin"] else "",
                                            "Criado em": _dt(u["criado_em"]), "Última cópia na nuvem": _dt(u["ultima_copia"])}
                                           for u in lista]), hide_index=True, use_container_width=True)
                st.markdown("**🔑 Redefinir a senha de alguém** (quando a pessoa esquecer)")
                with st.form("form_reset_senha", clear_on_submit=True):
                    alvo = st.selectbox("Usuário", [u["usuario"] for u in lista if not u["admin"]] or ["(nenhum outro usuário)"])
                    provisoria = st.text_input("Senha provisória (mínimo 6)")
                    if st.form_submit_button("Redefinir senha"):
                        r = _rpc("admin_redefinir_senha", {"p_sessao": _usuario()["sessao"], "p_usuario": alvo, "p_nova": provisoria})
                        (st.success if r and r.get("ok") else st.error)((r or {}).get("mensagem", "Erro."))
            except Exception as e:
                st.error(f"Não consegui carregar os usuários agora. Detalhe: {str(e)[:150]}")

    with t7:
        st.subheader("🩺 O que está salvo no app")
        st.caption("Tudo abaixo é lido agora do banco de dados. Se um número aqui não bater com o que você registrou, me avise.")
        _nv = nuvem_estado()
        if _nv["ativa"] and _nv["status"] == "ok":
            try:
                _q = pd.to_datetime(_nv["ultima"]).tz_convert("America/Recife").strftime("%d/%m/%Y %H:%M")
            except Exception:
                _q = str(_nv["ultima"])
            st.success(f"☁️ Guarda na nuvem: **ativa**. Última cópia: **{_q}**.")
        elif _nv["ativa"] and _nv["status"] == "vazia":
            st.info("☁️ Guarda na nuvem ativa, aguardando a primeira cópia.")
        elif _nv["ativa"]:
            st.error(f"☁️ Guarda na nuvem com problema: {_nv['erro'][:200]}")
        else:
            st.warning("☁️ Guarda na nuvem: desligada.")
        criado = get_config("banco_criado_em", "")
        if criado:
            st.write(f"**Banco de dados ativo desde:** {criado}")
        cont = {
            "Objetivos": "SELECT COUNT(*) FROM metas",
            "Blocos do cronograma": "SELECT COUNT(*) FROM topicos WHERE semana IS NOT NULL",
            "Blocos concluídos": "SELECT COUNT(*) FROM topicos WHERE status = 'Concluído'",
            "Blocos parciais": "SELECT COUNT(*) FROM topicos WHERE status = 'Parcial'",
            "Minutos estudados (total)": "SELECT COALESCE(SUM(minutos_estudados), 0) FROM topicos",
            "Registros de questões": "SELECT COUNT(*) FROM exercicios",
            "Questões resolvidas": "SELECT COALESCE(SUM(acertos + erros), 0) FROM exercicios",
            "Orientações que você editou": "SELECT COUNT(*) FROM orientacoes WHERE origem = 'usuario'",
        }
        cols = st.columns(2)
        for i, (rot, q) in enumerate(cont.items()):
            cols[i % 2].metric(rot, conn.execute(q).fetchone()[0])
        st.markdown("**Últimos registros de questões**")
        df_ult = pd.read_sql_query("""SELECT e.id AS "Nº", e.data AS Data, m.nome AS Matéria, t.nome AS Tópico,
                                       e.acertos AS Acertos, e.erros AS Erros
                                FROM exercicios e JOIN topicos t ON e.topico_id = t.id JOIN materias m ON t.materia_id = m.id
                                ORDER BY e.id DESC LIMIT 10""", conn)
        if df_ult.empty:
            st.info("Nenhuma questão registrada ainda.")
        else:
            st.dataframe(df_ult, hide_index=True, use_container_width=True)
        st.markdown("**Últimos blocos marcados**")
        df_bl = pd.read_sql_query("""SELECT t.nome AS Bloco, t.status AS Status, t.minutos_estudados AS Minutos
                                FROM topicos t WHERE t.status != 'Pendente' AND t.semana IS NOT NULL
                                ORDER BY t.semana DESC, t.dia DESC, t.ordem DESC LIMIT 10""", conn)
        if df_bl.empty:
            st.info("Nenhum bloco marcado como concluído ou parcial ainda.")
        else:
            st.dataframe(df_bl, hide_index=True, use_container_width=True)
        st.caption("Com a nuvem ativa, cada gravação é guardada fora do Streamlit (as 30 últimas versões ficam "
                   "guardadas). O backup em 📅 Cronogramas continua disponível como segurança extra.")

    with t6:
        if not _usuario() or _usuario()["admin"]:
            st.subheader("📅 Carregar o Cronograma CFO CBMPE 2027")
            st.write("Cria o objetivo **CFO CBMPE 2027** com 15 matérias e todos os blocos das 20 semanas "
                     "(12/10/2026 a 26/02/2027), cada um com semana, dia, bloco e minutos previstos.")
            c = conn.cursor()
            c.execute("SELECT id FROM metas WHERE nome = ?", (CRONO_META_NOME,))
            ja_existe = c.fetchone() is not None
            if ja_existe:
                st.warning("O cronograma já está carregado. Recarregar APAGA o progresso e as questões registradas nele.")
                confirmar = st.checkbox("Entendi. Quero apagar e carregar de novo.")
                if st.button("🔄 Recarregar cronograma", disabled=not confirmar):
                    n = carregar_cronograma_cfo(conn, substituir=True)
                    avisar(f"Cronograma recarregado: {n} blocos.", "success")
                    st.rerun()
            else:
                if st.button("🚀 Carregar cronograma", type="primary"):
                    n = carregar_cronograma_cfo(conn)
                    avisar(f"Cronograma carregado: {n} blocos. Veja em '🗓️ Cronograma'.", "success")
                    st.rerun()

        if not _usuario() or _usuario()["admin"]:
            st.markdown("---")
        c = conn.cursor()
        st.subheader("📤 Importar cronograma de outro edital")
        st.write("Envie o edital ao Claude e peça o arquivo **no formato do app**. Ele devolve um **.json**; envie aqui. "
                 "Se for um arquivo de **edital** (matérias e tópicos), ele vai para '⚙️ Gerenciador → 🧭 Planejar concurso novo'. "
                 "Se for um **cronograma pronto** (blocos com dia e hora), ele é importado direto.")
        arq_crono = st.file_uploader("Arquivo do cronograma (.json)", type=["json"], key="up_crono")
        eh_edital = False
        if arq_crono is not None:
            import json as _json
            try:
                _bruto = _json.loads(arq_crono.getvalue().decode("utf-8-sig"))
                eh_edital = isinstance(_bruto, dict) and "materias" in _bruto
            except Exception:
                _bruto = None
        eh_orient = arq_crono is not None and isinstance(_bruto, dict) and "orientacoes" in _bruto
        if eh_orient:
            itens_or, erros_or = ler_arquivo_orientacoes(_bruto)
            if erros_or:
                st.error("Não consegui ler as orientações. Problemas encontrados:")
                for e in erros_or:
                    st.write(f"- {e}")
            else:
                st.success(f"Arquivo de orientações conferido: {len(itens_or)} orientações.")
                st.dataframe(pd.DataFrame([{"Matéria": m, "Tópico": t} for m, t, _ in itens_or]),
                             use_container_width=True, hide_index=True)
                if st.button("✅ Salvar estas orientações", type="primary"):
                    for m, t, txt in itens_or:
                        salvar_orientacao(conn, m, t, txt)
                    avisar("Orientações salvas! Elas aparecem embaixo de cada bloco em '📅 Hoje'.")
                    st.rerun()
        elif arq_crono is not None and eh_edital:
            edital_lido, erros_ed = ler_arquivo_edital(_bruto)
            if erros_ed:
                st.error("Não consegui ler o edital. Problemas encontrados:")
                for e in erros_ed:
                    st.write(f"- {e}")
            else:
                st.success(f"Edital conferido: **{edital_lido['objetivo']}** · prova em "
                           f"{datetime.date.fromisoformat(edital_lido['data_prova']):%d/%m/%Y}")
                st.dataframe(pd.DataFrame([{"Matéria": m["nome"], "Pontos": m["pontos"], "Prioridade sugerida": m["prioridade"],
                                            "Tópicos": len(m["topicos"])} for m in edital_lido["materias"]]),
                             use_container_width=True, hide_index=True)
                if st.button("✅ Salvar este edital", type="primary"):
                    salvar_edital(conn, edital_lido)
                    avisar("Edital salvo! Agora vá em '⚙️ Gerenciador → 🧭 Planejar concurso novo' para marcar seu conhecimento e gerar o cronograma.")
                    st.rerun()
        elif arq_crono is not None:
            dados_crono, erros_crono = ler_arquivo_cronograma(arq_crono.getvalue())
            if erros_crono:
                st.error("Não consegui ler o arquivo. Problemas encontrados:")
                for e in erros_crono:
                    st.write(f"- {e}")
            else:
                itens_crono = dados_crono["itens"]
                df_prev = pd.DataFrame(itens_crono, columns=["Semana", "Dia", "Ordem", "Bloco", "Minutos", "Matéria", "Tópico"])
                n_sem = int(df_prev["Semana"].max())
                fim_crono = dados_crono["inicio"] + datetime.timedelta(weeks=n_sem - 1, days=4)
                st.success(f"Arquivo conferido: **{dados_crono['objetivo']}**")
                p1, p2, p3, p4 = st.columns(4)
                p1.metric("Semanas", n_sem)
                p2.metric("Blocos", len(df_prev))
                p3.metric("Matérias", df_prev["Matéria"].nunique())
                p4.metric("Horas", f"{df_prev['Minutos'].sum() / 60:.0f} h")
                st.caption(f"De {dados_crono['inicio']:%d/%m/%Y} a {fim_crono:%d/%m/%Y}"
                           + (f" · prova em {dados_crono['data_prova']}" if dados_crono['data_prova'] else ""))
                st.markdown("**Horas por matéria (confira antes de importar):**")
                resumo = (df_prev.groupby("Matéria")["Minutos"].sum() / 60).round(1).sort_values(ascending=False)
                st.dataframe(resumo.rename("Horas").reset_index(), use_container_width=True, hide_index=True)
                with st.expander("Ver os blocos da semana 1"):
                    df_s1 = df_prev[df_prev["Semana"] == 1].copy()
                    df_s1["Dia"] = df_s1["Dia"].apply(lambda d: DIAS_SEMANA[int(d)])
                    st.dataframe(df_s1.drop(columns=["Semana", "Ordem"]), use_container_width=True, hide_index=True)
                
                c.execute("SELECT id FROM metas WHERE nome = ?", (dados_crono["objetivo"],))
                existe_obj = c.fetchone() is not None
                pode_importar = True
                if existe_obj:
                    st.warning(f"Já existe um objetivo chamado '{dados_crono['objetivo']}'. Importar APAGA o progresso dele.")
                    pode_importar = st.checkbox("Entendi. Quero substituir.", key="conf_subst_crono")
                if st.button("✅ Importar este cronograma", type="primary", disabled=not pode_importar):
                    n = carregar_cronograma(conn, dados_crono["objetivo"], dados_crono["inicio"], itens_crono,
                                            dados_crono["tipo"], substituir=existe_obj)
                    avisar(f"Cronograma importado: {n} blocos. Veja em '🗓️ Cronograma'.", "success")
                    st.rerun()
        if not _usuario() or _usuario()["admin"]:
            st.download_button("⬇️ Baixar modelo (cronograma CFO em .json)", data=gerar_json_cronograma_cfo(),
                               file_name="modelo_cronograma.json", mime="application/json")

        st.markdown("---")
        st.subheader("💾 Backup do banco de dados")
        st.write("Baixe uma cópia do seu progresso de vez em quando. Se o servidor reiniciar e os dados sumirem, "
                 "basta enviar o arquivo de volta aqui.")
        with open(DB_PATH, "rb") as f_db:
            st.download_button("⬇️ Baixar backup (.db)", data=f_db.read(),
                               file_name=f"backup_estudos_{hoje_local():%Y-%m-%d}.db",
                               mime="application/octet-stream")
        arquivo_backup = st.file_uploader("Restaurar a partir de um backup (.db)", type=["db"])
        if arquivo_backup is not None:
            st.warning("Restaurar substitui TODOS os dados atuais pelos dados do arquivo enviado.")
            if st.button("♻️ Restaurar este backup"):
                conteudo = arquivo_backup.getvalue()
                if not conteudo.startswith(b"SQLite format 3"):
                    st.error("Esse arquivo não é um banco de dados válido.")
                else:
                    conn.close()  # fecha a conexão antes de trocar o arquivo
                    with open(DB_PATH, "wb") as f_out:
                        f_out.write(conteudo)
                    init_db()
                    avisar("Backup restaurado!", "success")
                    st.rerun()



        st.markdown("---")
        with st.expander("🗑️ Excluir dados (use com cuidado)"):
            st.warning("Isto apaga de verdade. Baixe o backup acima antes.")
            df_metas_del = pd.read_sql_query("SELECT id, nome FROM metas", conn)
            if df_metas_del.empty:
                st.info("Nenhum dado cadastrado no momento.")
            else:
                sel_meta_del = st.selectbox("Objetivo:", df_metas_del['nome'].tolist(), key="del_meta")
                m_id_del = int(df_metas_del[df_metas_del['nome'] == sel_meta_del]['id'].values[0])
                df_mats_del = pd.read_sql_query("SELECT id, nome FROM materias WHERE meta_id = ?", conn, params=(m_id_del,))
                opcoes_del = ["O objetivo inteiro (matérias, blocos e questões)"] + [f"Só a matéria: {nm}" for nm in df_mats_del['nome']]
                o_que = st.selectbox("O que apagar:", opcoes_del, key="del_oque")
                conf_del = st.checkbox(f"Confirmo que quero apagar: {o_que} de \"{sel_meta_del}\"", key="del_conf")
                if st.button("❌ Apagar", disabled=not conf_del, key="del_btn"):
                    try:
                        if o_que == opcoes_del[0]:
                            conn.execute("DELETE FROM metas WHERE id = ?", (m_id_del,))
                            conn.commit()
                            sobrou = conn.execute("SELECT COUNT(*) FROM metas WHERE id = ?", (m_id_del,)).fetchone()[0]
                        else:
                            nome_m = o_que.split(": ", 1)[1]
                            conn.execute("DELETE FROM materias WHERE meta_id = ? AND nome = ?", (m_id_del, nome_m))
                            conn.commit()
                            sobrou = conn.execute("SELECT COUNT(*) FROM materias WHERE meta_id = ? AND nome = ?", (m_id_del, nome_m)).fetchone()[0]
                        avisar(f"Apagado e conferido: {o_que}." if sobrou == 0 else "NÃO foi apagado. Tente de novo.",
                               "success" if sobrou == 0 else "error")
                    except Exception as e:
                        avisar(f"NÃO foi apagado. Erro: {e}", "error")
                    st.rerun()

def _pg_revisao():
    """Aba 🤖 Revisão da semana (IA)."""
    opcoes = {}
    for _mid, _mnome in conn.execute("SELECT id, nome FROM metas WHERE ativa = 1 ORDER BY id").fetchall():
        if meta_tem_cronograma(_mid, conn):
            opcoes[_mnome] = int(_mid)
    if not opcoes:
        st.info("A revisão da semana aparece quando você tiver um cronograma carregado.")
        return
    mid = opcoes[escolher_objetivo(list(opcoes), "Objetivo:", "obj_revisao")]
    cfg = config_prova(conn, mid)
    try:
        df = analise_desempenho(conn, mid, cfg=cfg) if cfg else None
    except Exception:
        df = None
    secao_revisao_semana(conn, mid, df)

def _pg_avanco_edital():
    """NOVO (21/11/2026): aba 📖 Avanço no edital. Quanto do conteúdo programático (Anexo II do edital
    CBMPE 002/2026, 2º Tenente) já foi estudado, por matéria e no total. Não altera nenhuma outra análise."""
    r = conn.execute("SELECT id FROM metas WHERE nome = ?", (CRONO_META_NOME,)).fetchone()
    if not r:
        st.info(f"O avanço no edital aparece quando o cronograma '{CRONO_META_NOME}' estiver carregado.")
        return
    mid = int(r[0])
    hoje = hoje_local()
    linhas, resumo, av_p, es_p = avanco_edital_meta(conn, mid)
    av_s, _ = edital_cfo.avanco_global(resumo, ponderado=False)
    completos = sum(1 for l in linhas if l["avanco"] >= 0.999)

    st.subheader("📖 Avanço no edital")
    st.caption("Base: conteúdo programático do edital CBMPE nº 002/2026 (Anexo II, 2º Tenente QOC), "
               f"dividido em {len(linhas)} itens. Cada item vale a média dos blocos de conteúdo que o cobrem: "
               "✅ Concluí = 100% · ⏳ Fiz parte = 50% · ainda não estudado = 0%. "
               "Blocos de lei seca, revisão, questões, redação e simulado não contam.")
    c1, c2, c3 = st.columns(3)
    c1.metric("Edital estudado (peso na prova)", f"{av_p:.0%}",
              (f"{(av_p - es_p) * 100:+.0f} pontos vs o cronograma ({es_p:.0%} até hoje)" if es_p is not None else None),
              delta_color="normal", border=True,
              help="Média das matérias ponderada pelo número de questões de cada uma na prova (Tabela 10.2).")
    c2.metric("Média simples das matérias", f"{av_s:.0%}", border=True,
              help="Todas as matérias com o mesmo peso.")
    c3.metric("Itens do edital completos", f"{completos} de {len(linhas)}", border=True)
    st.progress(min(1.0, av_p), text=f"Avanço global ponderado: {av_p:.1%}")
    _dias_prova = (datetime.date(2027, 2, 28) - hoje).days
    if _dias_prova > 0 and av_p < 1:
        st.caption(f"Faltam {1 - av_p:.0%} do edital e {_dias_prova} dias até a prova (28/02/2027): "
                   f"para fechar tudo, avance em média {(1 - av_p) / (_dias_prova / 7):.1%} do edital por semana.")

    tab = []
    for m, (av, es, n_it, n_ok) in resumo.items():
        tab.append({"Matéria": m, "Avanço": round(av * 100), "Previsto até hoje": round(es * 100) if es is not None else None,
                    "Diferença": (round((av - es) * 100) if es is not None else None),
                    "Itens completos": f"{n_ok} de {n_it}", "Questões na prova": edital_cfo.QUESTOES_PROVA[m]})
    df_tab = pd.DataFrame(tab).sort_values(["Diferença", "Questões na prova"], ascending=[True, False])
    st.dataframe(df_tab, hide_index=True, width="stretch", column_config={
        "Avanço": st.column_config.ProgressColumn("Avanço (%)", min_value=0, max_value=100, format="%d%%"),
        "Previsto até hoje": st.column_config.ProgressColumn("Previsto até hoje (%)", min_value=0, max_value=100, format="%d%%"),
        "Diferença": st.column_config.NumberColumn("Diferença (pontos)", format="%+d",
                                                   help="Negativo = atrás do cronograma nesta matéria.")})
    st.caption("Previsto até hoje = quanto da matéria já estaria estudado se você tivesse feito todos os blocos "
               "marcados no cronograma até ontem. Quando o app reorganiza o cronograma, o previsto acompanha. "
               "As matérias mais atrasadas aparecem primeiro.")

    st.markdown("**Itens do edital por matéria** (toque para abrir)")
    for m in df_tab["Matéria"]:
        av, es, n_it, n_ok = resumo[m]
        with st.expander(f"{m}: {av:.0%} · {n_ok} de {n_it} itens completos"):
            for l in [x for x in linhas if x["materia"] == m]:
                icone = "✅" if l["avanco"] >= 0.999 else ("⏳" if l["avanco"] > 0 else "⬜")
                st.markdown(f"{icone} **{l['item']}** · {l['avanco']:.0%}")
                if not l["blocos"]:
                    st.caption("⚠️ Nenhum bloco do cronograma cobre este item.")
                else:
                    st.caption(" · ".join(f"{'✅' if stt == 'Concluído' else ('⏳' if stt == 'Parcial' else '⬜')} "
                                          f"{nome.split(' · ', 1)[-1]}" + (f" ({nome[:13]})" if ' · ' in nome else "")
                                          for nome, stt in l["blocos"]))


# =============================================================================
# NOVO (25/11/2026): 📚 JÁ ESTUDADOS — consulta dos blocos concluídos/parciais
# (orientação, apostila e pedido do caderno), sem mexer no progresso.
# =============================================================================

# -----------------------------------------------------------------------------
# NOVO (03/12/2026): 📖 APOSTILAS — biblioteca de todas as apostilas, por matéria
# Monta sozinha a partir dos links das orientações dos blocos (📘) e do catálogo de revisão (📄).
# -----------------------------------------------------------------------------
_LINK_MD = _re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")

# NOVO (03/12/2026): busca DENTRO das apostilas. O texto de cada PDF fica em docs/indice_apostilas.json,
# atualizado sozinho pelo robô do GitHub (gerar_indice_apostilas.py) sempre que entra um PDF novo.
INDICE_APOSTILAS_PATH = os.path.join(BASE_DIR, "docs", "indice_apostilas.json")
_URL_DOCS = "/sistema-de-estudos/"

def _sem_acento(txt):
    import unicodedata as _ud
    txt = _ud.normalize("NFD", str(txt or ""))
    return _re.sub(r"\s+", " ", "".join(c for c in txt if _ud.category(c) != "Mn").lower()).strip()

@st.cache_data(show_spinner=False)
def _indice_apostilas(_mtime):
    try:
        with open(INDICE_APOSTILAS_PATH, encoding="utf-8") as f:
            return _json_esc.load(f).get("apostilas", {})
    except Exception:
        return {}

def texto_da_apostila(url):
    """Texto (minúsculo e sem acento) do PDF publicado em docs/, ou '' se não estiver no índice."""
    try:
        mtime = os.path.getmtime(INDICE_APOSTILAS_PATH)
    except OSError:
        return ""
    rel = url.split("?")[0].split(_URL_DOCS, 1)[-1]
    return _indice_apostilas(mtime).get(rel, "")

def _acha(texto, termo):
    """Posição do termo no começo de uma palavra (\"etica\" acha \"ética\", mas não \"genética\"); -1 se não achar.
    Com várias palavras, acha o trecho exato ou, se não houver, exige todas as palavras no texto."""
    m = _re.search(r"(?<![a-z0-9])" + _re.escape(termo), texto)
    if m:
        return m.start()
    palavras = termo.split()
    if len(palavras) > 1:
        pos = [_acha(texto, p) for p in palavras]
        if all(p >= 0 for p in pos):
            return pos[0]
    return -1

def _trecho(texto, termo, folga=70):
    i = _acha(texto, termo)
    if i < 0:
        return ""
    ini, fim = max(0, i - folga), min(len(texto), i + len(termo.split()[0]) + folga)
    return ("…" if ini else "") + texto[ini:fim] + ("…" if fim < len(texto) else "")

def _titulo_sem_numero(titulo):
    """'Física 2 – Dinâmica…' -> 'Dinâmica…' (a posição na lista segue a ordem do cronograma)."""
    return _re.sub(r"^[^\d–—]{2,40}?\s\d{1,2}\s*[–—-]\s*", "", titulo).strip() or titulo

def catalogo_apostilas(conn, meta_id):
    """Lista de dicts {materia, assunto, titulo, url, tipo, status, data, ordem}."""
    inicio = datetime.date.fromisoformat(get_config(f"cronograma_inicio_{meta_id}", CRONO_INICIO.isoformat()))
    grupos = {}
    for tid, materia, nome, sem, dia, stt in conn.execute(
            """SELECT t.id, m.nome, t.nome, t.semana, t.dia, t.status FROM topicos t JOIN materias m ON t.materia_id = m.id
               WHERE m.meta_id = ? AND t.semana IS NOT NULL ORDER BY t.semana, t.dia, t.ordem""", (int(meta_id),)):
        base = topico_sem_prefixo(nome)
        for pre in ("Continuação: ", "Lei seca: "):
            if base.startswith(pre):
                base = base[len(pre):]
        g = grupos.setdefault((materia, base), {"nome": nome, "status": [], "data": None, "ordem": len(grupos)})
        g["status"].append(stt)
        if g["data"] is None:
            g["data"] = inicio + datetime.timedelta(days=(sem - 1) * 7 + dia)
    itens, vistos = [], set()
    for (materia, base), g in grupos.items():
        ori = buscar_orientacao(conn, materia, g["nome"]) or ""
        situ = ("concluído" if all(x == "Concluído" for x in g["status"]) else
                "em andamento" if any(x in ("Concluído", "Parcial") for x in g["status"]) else "a estudar")
        for titulo, url in _LINK_MD.findall(ori):
            if not url.lower().split("?")[0].endswith(".pdf"):
                continue   # só PDFs (fica de fora o link da pasta "todos os PDFs")
            if url in vistos:
                continue
            vistos.add(url)
            itens.append({"materia": materia, "assunto": base, "titulo": _re.sub(r"\s*\(PDF\)\s*$", "", titulo).strip(),
                          "url": url, "tipo": "bloco", "status": situ, "data": g["data"], "ordem": g["ordem"]})
    for (materia, assunto), x in apostilas_revisao().items():
        if x["url"] in vistos:
            continue
        vistos.add(x["url"])
        g = grupos.get((materia, assunto))
        itens.append({"materia": materia, "assunto": assunto, "titulo": x.get("titulo") or f"Revisão – {assunto}",
                      "url": x["url"], "tipo": "revisao", "status": None, "data": g["data"] if g else None,
                      "ordem": g["ordem"] + 0.5 if g else 10 ** 6})
    return itens

def _pg_apostilas(cabecalho=True):
    if cabecalho:
        st.header("📖 Apostilas")
    st.caption("Todas as apostilas, por matéria, numeradas na ordem dos blocos do cronograma. 📘 = apostila do bloco · "
               "📄 = apostila de revisão. Toque no nome para abrir o PDF. Cada apostila nova entra aqui sozinha. "
               "A busca procura também DENTRO das apostilas (ex.: valor, ética, peculato).")
    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    metas_crono = [r for _, r in df_metas.iterrows() if meta_tem_cronograma(r['id'], conn)]
    if not metas_crono:
        st.info("Nenhum cronograma carregado ainda.")
        return
    nomes = [r['nome'] for r in metas_crono]
    meta_sel = escolher_objetivo(nomes, "Objetivo:", "obj_apostilas")
    meta_id = int([r['id'] for r in metas_crono if r['nome'] == meta_sel][0])
    itens = catalogo_apostilas(conn, meta_id)
    if not itens:
        st.info("Ainda não há apostilas publicadas para este objetivo.")
        return
    cont = {}
    for x in itens:
        cont[x["materia"]] = cont.get(x["materia"], 0) + 1
    ordem_mat = [m for m in QUESTOES_PROVA_CFO if m in cont] + sorted(m for m in cont if m not in QUESTOES_PROVA_CFO)
    rot = {f"{m} ({cont[m]})": m for m in ordem_mat}
    c1, c2 = st.columns([1, 1])
    with c1:
        esc = st.selectbox("Matéria", ["Todas as matérias (" + str(len(itens)) + ")"] + list(rot), key="apost_mat")
    with c2:
        busca = st.text_input("🔎 Buscar", key="apost_busca", placeholder="ex.: hierarquia, juros, fogo")
    so_estudadas = st.toggle("Só as de assuntos que já estudei", key="apost_so_est")
    mat = rot.get(esc)
    # posição de cada apostila dentro da matéria, na ordem dos blocos do cronograma
    itens.sort(key=lambda x: (ordem_mat.index(x["materia"]) if x["materia"] in ordem_mat else 99, x["ordem"]))
    _pos = {}
    for x in itens:
        if x["tipo"] == "bloco":
            _pos[x["materia"]] = _pos.get(x["materia"], 0) + 1
            x["pos"] = _pos[x["materia"]]
    sel = [x for x in itens if (mat is None or x["materia"] == mat)]
    if busca.strip():
        b = _sem_acento(busca)
        achados = []
        for x in sel:
            if _acha(_sem_acento(x["titulo"] + " " + x["assunto"] + " " + x["materia"]), b) >= 0:
                x["trecho"] = ""
                achados.append(x)
            else:
                txt = texto_da_apostila(x["url"])
                if _acha(txt, b) >= 0:
                    x["trecho"] = _trecho(txt, b)
                    achados.append(x)
        sel = achados
    if so_estudadas:
        sel = [x for x in sel if x["tipo"] == "revisao" or x["status"] in ("concluído", "em andamento")]
    if not sel:
        st.caption("Nenhuma apostila encontrada com esse filtro.")
        return
    st.caption(f"{len(sel)} apostila(s)")
    mat_atual = None
    for x in sel:
        if mat is None and x["materia"] != mat_atual:
            mat_atual = x["materia"]
            st.markdown(f"#### {mat_atual}")
        icone = "📄" if x["tipo"] == "revisao" else "📘"
        if x["tipo"] == "revisao":
            sit = "revisão"
        else:
            sit = {"concluído": "✅ estudado", "em andamento": "⏳ em andamento"}.get(
                x["status"], f"📅 bloco em {x['data']:%d/%m}" if x["data"] else "a estudar")
        num = f"{x['pos']}. " if x["tipo"] == "bloco" else ""
        achou = (f"  \n<span style='font-size:13px'>🔎 achado dentro da apostila: <i>{x['trecho']}</i></span>"
                 if x.get("trecho") else "")
        st.markdown(f"{icone} {num}**[{_titulo_sem_numero(x['titulo'])}]({x['url']})**  \n"
                    f"<span style='color:gray;font-size:13px'>{x['assunto'][:90]} · {sit}</span>{achou}",
                    unsafe_allow_html=True)

def _pg_estudados(cabecalho=True):
    if cabecalho:
        st.header("📚 Já estudados")
    st.caption("Blocos que você já marcou como concluídos (ou feitos em parte). Aqui você consulta a orientação, "
               "abre a apostila e copia o pedido do caderno de questões. Nada aqui altera o seu progresso.")
    df_metas = pd.read_sql_query("SELECT id, nome FROM metas WHERE ativa = 1", conn)
    metas_crono = [r for _, r in df_metas.iterrows() if meta_tem_cronograma(r['id'], conn)]
    if not metas_crono:
        st.info("Nenhum cronograma carregado ainda.")
        return
    nomes = [r['nome'] for r in metas_crono]
    meta_sel = escolher_objetivo(nomes, "Objetivo:", "obj_estudados")
    meta_id = int([r['id'] for r in metas_crono if r['nome'] == meta_sel][0])
    df = pd.read_sql_query("""
        SELECT t.id, t.nome, t.bloco, t.minutos_planejados, t.minutos_estudados, t.status, t.anotacao,
               t.semana, t.dia, t.ordem, m.nome AS materia
        FROM topicos t JOIN materias m ON t.materia_id = m.id
        WHERE m.meta_id = ? AND t.status IN ('Concluído', 'Parcial')
        ORDER BY t.semana DESC, t.dia DESC, t.ordem DESC""", conn, params=(meta_id,))
    if df.empty:
        st.info("Você ainda não marcou nenhum bloco como concluído ou feito em parte.")
        return
    # NOVO (25/11/2026): uma sub-aba por matéria
    busca = st.text_input("Procurar no assunto (vale para todas as matérias)", key="est_busca",
                          placeholder="ex.: peculato, art. 9º")
    so_apost = st.toggle("Mostrar só os que têm apostila", key="est_apost")
    if busca.strip():
        df = df[df["nome"].str.contains(busca.strip(), case=False, regex=False)]
    linhas = {}
    for _, row in df.iterrows():
        ori = buscar_orientacao(conn, row['materia'], row['nome']) or ""
        if so_apost and "Apostila" not in ori:
            continue
        linhas.setdefault(row['materia'], []).append((row, ori))
    if not linhas:
        st.info("Nenhum bloco encontrado com esses filtros.")
        return
    materias = sorted(linhas)
    st.caption("Toque no nome da matéria para ver os blocos dela. Arraste as abas para o lado se não couberem na tela.")
    for aba, mat in zip(st.tabs([f"{m} ({len(linhas[m])})" for m in materias]), materias):
        with aba:
            itens = linhas[mat]
            st.caption(f"{len(itens)} bloco(s) de {mat}. Os mais recentes aparecem primeiro.")
            for row, ori in itens[:100]:
                icone = "✅" if row['status'] == "Concluído" else "⏳"
                nome = str(row['nome'])
                data_txt = nome.split(' · ', 1)[0] if ' · ' in nome else ""
                conteudo = nome.split(' · ', 1)[-1]
                tem_ap = " 📄" if "Apostila" in ori else ""
                with st.expander(f"{icone}{tem_ap} {conteudo[:90]}" + (f" ({data_txt})" if data_txt else "")):
                    st.markdown(f"**Conteúdo:** {conteudo}")
                    st.caption(f"{row['bloco']} · estudado: {int(row['minutos_estudados'] or 0)} de "
                               f"{int(row['minutos_planejados'] or 0)} min · {row['status']}")
                    if ori:
                        st.info("📌 **Orientação**\n\n" + ori)
                    else:
                        st.caption("Este bloco não tem orientação cadastrada.")
                    reg = conn.execute("SELECT estudado FROM topicos WHERE id = ?", (int(row['id']),)).fetchone()
                    estudado = ((reg[0] if reg else "") or "").strip()
                    if estudado:
                        st.markdown("**📝 O que você anotou que estudou:**")
                        st.write(estudado)
                    if row['materia'] != RED:
                        n_q = st.select_slider("Questões do caderno", options=[10, 20, 30, 40, 50], value=40,
                                               key=f"est_n_{row['id']}")
                        ped = texto_pedido_caderno(row, ori, row['anotacao'] or "", n_q, estudado)
                        botao_copiar(ped, f"est_cad_{row['id']}", "📋 Copiar pedido do caderno")
            if len(itens) > 100:
                st.caption("Mostrando os 100 mais recentes desta matéria. Use a busca para achar os outros.")

if menu == "📅 Hoje":
    _pg_hoje()
elif menu == "🗓️ Cronograma":
    _pg_cronograma()
elif menu == "📝 Questões":
    _pg_questoes()
elif menu == "🏁 Simulados":
    st.header("🏁 Simulados")
    _aba_res, _aba_ped = st.tabs(["📥 Resultados", "🎯 Pedir simulado"])
    with _aba_res:
        _pg_sim_resultados()
    with _aba_ped:
        _pg_sim_pedir()
elif menu == "✍️ Redações":
    _pg_redacoes()
elif menu == "📊 Desempenho":
    st.header("📊 Desempenho")
    _aba_ev, _aba_ed, _aba_pr, _aba_rv = st.tabs(["📈 Evolução", "📖 Avanço no edital", "🧠 Prioridades", "🤖 Revisão da semana"])
    with _aba_ev:
        _pg_evolucao()
    with _aba_ed:
        _pg_avanco_edital()
    with _aba_pr:
        _pg_analise()
    with _aba_rv:
        _pg_revisao()
elif menu == "📚 Já estudados":
    # NOVO (28/12/2026): Já estudados e Apostilas numa página só, em duas abas
    st.header("📚 Já estudados e apostilas")
    _t_est, _t_ap = st.tabs(["✅ Blocos estudados", "📖 Todas as apostilas"])
    with _t_est:
        _pg_estudados(cabecalho=False)
    with _t_ap:
        _pg_apostilas(cabecalho=False)
elif menu == "🏃 Treino":
    _cfg_t = _taf_cfg()
    _perfil_t = _taf_perfil_ligado()
    if not _perfil_t:
        st.header("🏃 Treino")
        tela_ligar_taf(_cfg_t, "pagina")
    else:
        _tipo_t = None
        try:
            _mt = conn.execute("SELECT id FROM metas WHERE nome = ?", (CRONO_META_NOME,)).fetchone()
            _ce = ler_escala(_mt[0]) if _mt else None
            if _ce and _ce.get("ativa"):
                _tipo_t = tipo_do_dia(_ce, hoje_local())
        except Exception:
            _tipo_t = None
        taf_modulo.pagina_treino(_cfg_t[1], _cfg_t[0], _perfil_t, _tipo_t, hoje_local(),
                                 ia=gemini_texto if _gemini_cfg()[0] else None,
                                 admin=bool(_usuario() and _usuario().get("admin")))
elif menu == "⚙️ Gerenciador":
    st.header("⚙️ Gerenciador")
    _sec = st.radio("Seção", ["🛠️ Ferramentas e dados", "🧭 Planejar concurso novo"], horizontal=True,
                    label_visibility="collapsed", key="ger_secao")
    if _sec.startswith("🧭"):
        _pg_planejar()
    else:
        _pg_gerenciador()

sincronizar_se_mudou()
conn.close()
