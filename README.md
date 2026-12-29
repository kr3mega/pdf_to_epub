# PDF → EPUB 3 Agent Engineering Pipeline

[![CI](https://github.com/kr3mega/pdf_to_epub/actions/workflows/ci.yml/badge.svg)](https://github.com/kr3mega/pdf_to_epub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Arquitetura modular e protocolo operacional (`AGENTS.md`) para agentes de IA que convertem PDFs técnicos (programação, matemática, engenharia) em **EPUB 3 reflowable compatível com Kindle / E-Ink**, com validação determinística em malha fechada.

> **Aviso de direitos autorais:** Este repositório contém exclusivamente o protocolo de engenharia de agentes, o pipeline genérico parametrizado e testes sintéticos. Nenhum livro protegido por direitos autorais (`*.pdf` / `*.epub`) deve ser versionado.

## Por que um pipeline em malha fechada?

Conversores ingênuos (`get_text()` → HTML) falham silenciosamente em PDFs técnicos gerados por diagramadores ou Calibre:
- achatam a indentação de blocos de código;
- duplicam ou trocam imagens entre páginas (identificável por hash MD5 + inspeção visual);
- quebram tabelas em fronteiras de página deixando linhas brancas fora da grade ou cabeçalhos fantasmas;
- corrompem fórmulas rasterizadas e cortam texto na margem direita;
- produzem XHTML com entidades nomeadas ou CSS que quebra o Modo Escuro no Kindle.

O protocolo completo de detecção, mitigação e auditoria está em [`AGENTS.md`](AGENTS.md).

## Estrutura do Projeto

```text
.
├── AGENTS.md                 # Especificação operacional em 6 fases + 5 portões de QA
├── README.md                 # Visão geral e guia de execução
├── requirements.txt          # Dependências mínimas (pymupdf, lxml)
├── book.config.example.json  # Modelo declarativo de metadados, seções e notas
├── pipeline/
│   ├── extract_pdf.py        # PDF -> IR JSON (bbox, spans, rects, boxes, imagens MD5, links)
│   ├── parse_document.py     # Auditoria forense do IR (duplicatas, fantasmas, código, subtítulos)
│   ├── reconstructions.py    # Primitivas HTML/CSS (frações, raízes, fórmulas)
│   ├── table_overrides.py    # Renderizador XHTML5 + contrato de overrides/supressão
│   ├── code_fixes.py         # Normalização segura em <pre> + contrato de vetores de indentação
│   ├── book.css              # CSS reflowable agnóstico a tema (E-Ink + Modo Escuro)
│   ├── build_epub.py         # Empacotador EPUB 3 (OPF, nav.xhtml, toc.ncx, ZIP_STORED)
│   └── audit_epub.py         # Auditoria multi-camada + integração opcional com EPUBCheck
├── tests/
│   └── smoke_test.py         # Teste end-to-end com PDF sintético gerado em tempo de execução
└── docs/
    └── BENCHMARK_RELATORIO.md # Métricas anonimizadas do benchmark real (455 páginas)
```

## Instalação

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

Para validação oficial W3C, baixe o `epubcheck.jar` (Java 8+) em uma pasta local ignorada pelo Git (ex.: `tools/epubcheck/epubcheck.jar`) e informe via `--epubcheck-jar` ou variável de ambiente `EPUBCHECK_JAR`.

## Uso

```bash
# 1) Copie e ajuste a configuração do livro (ignorado pelo .gitignore)
cp book.config.example.json book.config.json

# 2) Extrair IR geométrico + imagens únicas por MD5
python pipeline/extract_pdf.py --pdf path/to/book.pdf --work-dir work --config book.config.json

# 3) Auditar anomalias do IR antes de montar o EPUB
python pipeline/parse_document.py --work-dir work

# 4) Gerar EPUB 3 reflowable compatível com Kindle
python pipeline/build_epub.py --work-dir work --out output/book.epub --config book.config.json

# 5) Auditar XML, mídia, referências, cobertura de tokens e EPUBCheck
python pipeline/audit_epub.py --pdf path/to/book.pdf --epub output/book.epub --work-dir work --epubcheck-jar tools/epubcheck/epubcheck.jar --body-start-page 3
```

Todas as flags também aceitam variáveis de ambiente (`PDF_PATH`, `WORK_DIR`, `EPUB_PATH`, `BOOK_CONFIG`, `EPUBCHECK_JAR`).

## Verificação Automática

```bash
python -m py_compile pipeline/*.py tests/smoke_test.py
python tests/smoke_test.py
```

Com `EPUBCHECK_JAR` definido, `tests/smoke_test.py` valida automaticamente o EPUB sintético no W3C EPUBCheck oficial.

## Benchmark de Referência

Execução real em um livro técnico de programação de **455 páginas** (detalhes em [`docs/BENCHMARK_RELATORIO.md`](docs/BENCHMARK_RELATORIO.md)):

- **W3C `EPUBCheck v5.4.0`:** `0 erros fatais / 0 erros / 0 advertências / 0 informações`
- **Cobertura de tokens:** **`99,92%`** (`61` tokens de delta justificados)
- **Blocos compostos indentados:** **`109 / 109`** (`ast.parse`: `94` OK, `15` demo/REPL/errata original, `0` falhas)
- **Inventário de imagens (MD5):** **`149 / 149`** contabilizadas (`135` empacotadas + `14` substituídas/omitidas)
- **QA visual (`600×900`):** `0` erros de console, `0` imagens quebradas, `0` overflow horizontal

## Licença

Distribuído sob a licença [MIT](LICENSE).
