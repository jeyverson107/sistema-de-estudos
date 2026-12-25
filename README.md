# Sistema de estudos (CFO CBMPE)

App em Streamlit para organizar os estudos e o treino do TAF: cronograma pela escala de serviço, questões,
simulados, redações, revisões e a página 🏃 Treino (a mesma do app do TAF).

## Arquivos principais

| Arquivo | Para que serve |
|---|---|
| `app.py` | O app (telas, cronograma, questões, simulados, revisões). |
| `edital_cfo.py` | Itens do edital e avanço por matéria. |
| `taf_modulo.py` | Página 🏃 Treino: lê e grava o arquivo de treino do app do TAF. |
| `taf_base.py` | Cálculos do TAF copiados do app do TAF (índices, simulado, IA). Uma fonte só. |
| `componentes/cronometro_taf/` | Cronômetro do treino (mesmo do app do TAF). |
| `orientacoes_cfo.json`, `docs/` | Orientações dos blocos, apostilas e revisões publicadas no GitHub Pages. |

## Secrets que o app precisa (Streamlit → Settings → Secrets)

Os valores NUNCA vão para este repositório (ele é público). Guarde uma cópia num lugar seguro.

```toml
GEMINI_API_KEY = "..."          # chave do Google AI Studio (IA: análise do bloco, revisão da semana, treino)
GEMINI_MODEL = "..."            # opcional; se faltar, o app usa o padrão do código

[nuvem]                         # Supabase: contas, login e o banco de cada pessoa
url = "https://....supabase.co"
chave_publica = "..."           # chave "anon"/publishable do projeto

[taf]                           # treino: SEMPRE no final dos Secrets
token = "..."                   # o mesmo GITHUB_TOKEN do app do TAF
repo = "..."                    # o mesmo DATA_REPO do app do TAF (repositório PRIVADO dos dados de treino)
```

- Chaves soltas (como `GEMINI_API_KEY`) ficam no começo; as seções (`[nuvem]`, `[taf]`) depois. Uma linha solta
  colocada abaixo de uma seção passa a fazer parte dela.
- Sem `[taf]`, a página 🏃 Treino não aparece e o resto funciona normalmente.

## Proteções

- Cada pessoa entra com usuário e senha e só vê o próprio banco (Supabase com RLS; senhas com bcrypt; 5 erros = 15 min de bloqueio).
- O banco de cada pessoa guarda as 30 últimas versões e a última de cada dia dos últimos 30 dias (no Supabase).
- Para ligar o treino, a conta precisa do nome do perfil **e do PIN** do app do TAF.
- O banco de editais do TAF (compartilhado) só é alterado pela conta do dono do app.
