# -*- coding: utf-8 -*-
"""Gera docs/indice_apostilas.json: o texto de cada apostila (PDF) da pasta docs/,
usado pela busca da tela 📖 Apostilas do app para achar assuntos DENTRO das apostilas
(ex.: "valor", "ética", "PCIIF"), e não só pelo título.

Roda sozinho no GitHub (robô .github/workflows/indice-apostilas.yml) sempre que um PDF
novo entra na pasta docs/. Para rodar na mão: python gerar_indice_apostilas.py
"""
import glob
import json
import logging
import os
import re
import unicodedata

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)  # esconde avisos de fontes com emoji

BASE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(BASE, "docs")
SAIDA = os.path.join(DOCS, "indice_apostilas.json")


def normalizar(txt):
    """Minúsculas, sem acento e com espaços simples (a busca do app faz o mesmo com o que você digita)."""
    txt = unicodedata.normalize("NFD", txt or "")
    txt = "".join(c for c in txt if unicodedata.category(c) != "Mn").lower()
    txt = re.sub(r"-\s*\n\s*", "", txt)          # junta palavras quebradas por hífen no fim da linha
    return re.sub(r"\s+", " ", txt).strip()


def main():
    indice = {}
    for caminho in sorted(glob.glob(os.path.join(DOCS, "**", "*.pdf"), recursive=True)):
        rel = os.path.relpath(caminho, DOCS).replace(os.sep, "/")
        try:
            texto = "\n".join((p.extract_text() or "") for p in PdfReader(caminho).pages)
        except Exception as e:  # PDF com defeito: registra vazio e segue
            print("Não consegui ler", rel, e)
            texto = ""
        indice[rel] = normalizar(texto)
    with open(SAIDA, "w", encoding="utf-8") as f:
        json.dump({"versao": 1, "apostilas": indice}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(indice)} apostilas indexadas em {os.path.relpath(SAIDA, BASE)}")


if __name__ == "__main__":
    main()
