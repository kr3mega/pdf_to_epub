# AGENTS.md — Engenharia de Agentes para Conversão PDF → EPUB 3 de Máxima Fidelidade

> **Escopo:** Este documento define o protocolo operacional, a arquitetura de pipeline, as invariantes inegociáveis e os portões determinísticos de verificação para agentes de IA que convertem PDFs técnicos (especialmente livros de programação, matemática, ciência e engenharia) em **EPUB 3 reflowable compatível com Kindle / E-Ink**.
>
> **Princípio Central (*Zero Blind Delivery*):** Um agente nunca deve tratar conversão de PDF como extração textual ingênua (`get_text()` → HTML). PDFs gerados por ferramentas de diagramação ou conversores (ex.: Calibre, InDesign, LaTeX) perdem semântica, achatam indentação, duplicam/invertem assets, cortam cabeçalhos e quebram tabelas em fronteiras de página. Toda conversão precisa operar em **malha fechada** com evidência geométrica, inspeção visual e validação formal.

---

## 1. Missão e Postura do Agente

1. **Fidelidade acima de automação cega:** Quando heurísticas geométricas falham em casos isolados (tabelas quebradas, fórmulas rasterizadas, imagens corrompidas), o agente deve aplicar *overrides* declarativos explícitos — nunca mascarar a perda com regex genéricas.
2. **Preservação editorial explícita:** Nunca reescrever silenciosamente o texto ou código do autor. Diferenciar claramente:
   - **Normalização mecânica segura** (ex.: aspas tipográficas → ASCII e travessões de subtração → `-` *exclusivamente* dentro de `<pre><code>`).
   - **Reconstrução de corrupção comprovada do PDF** (ex.: imagem duplicada errada, fórmula truncada, cabeçalho cortado na margem).
   - **Errata editorial/técnica do original** (manter fielmente o texto/código do autor e anexar `[Nota de errata: ...]`, consolidando todas em um apêndice `erratas.xhtml`).
3. **Alinhamento de escopo antes da mutação:** Antes de iniciar a conversão, confirmar com o usuário:
   - Arquivo-fonte exato (quando houver múltiplas cópias/anexos).
   - Política para indentação de código perdido (reconstruir 4 espaços + `ast.parse` vs. manter literal).
   - Política para erros originais do autor (preservar com notas de errata vs. corrigir diretamente).
   - Escopo de reconstrução HTML/CSS para elementos corrompidos e geração de relatório de auditoria.
4. **Preservação do original e higiene de ambiente:**
   - **Nunca** modificar o PDF-fonte.
   - **Nunca** instalar pacotes globais no SO sem autorização; usar runners isolados (ex.: JAR local do `EPUBCheck` via Java, `.venv` ignorado no git).
   - **Nunca** commitar PDFs/EPUBs protegidos por direitos autorais em repositórios públicos (incluir `*.pdf`, `*.epub` e `scratch/` no `.gitignore`).

---

## 2. Arquitetura Modular de Referência

Separar estritamente extração, conteúdo declarativo, montagem do pacote e auditoria. Proibido concentrar tudo em um script monolítico.

```text
pipeline/
├── extract_pdf.py        # PDF -> IR JSON estruturado (spans, rects, boxes, imagens MD5, links)
├── parse_document.py     # Auditoria de seções, ícones de capítulo e blocos de código candidatos
├── reconstructions.py    # Reconstruções HTML/CSS verificadas (figuras/fórmulas/trechos em imagem)
├── table_overrides.py    # Overrides declarativos + regras de supressão (page, y_min, y_max, tipos)
├── code_fixes.py         # Vetores explícitos de indentação + trims de prosa + notas de errata
├── book.css              # CSS reflowable agnóstico a tema (E-Ink + Modo Escuro Kindle)
├── build_epub.py         # Montador EPUB 3 (OPF, nav.xhtml, toc.ncx, XHTML5, mídia, ZIP)
└── audit_epub.py         # Auditoria multi-camada + EPUBCheck oficial + relatório Markdown
```

**Por que separar `table_overrides.py` e `code_fixes.py`?**
- **Zero duplicação de tokens:** `code_fixes.py` armazena apenas *vetores compactos de nível de indentação* (ex.: `"0112120"`) indexados por `(página, prefixo_da_primeira_linha)`, aplicados diretamente aos tokens extraídos do IR. Re-digitar milhares de linhas de código introduz erros humanos de transcrição.
- **Reprodutibilidade determinística:** Reexecutar `build_epub.py` sempre produz o mesmo pacote lógico, e correções pontuais de layout não exigem re-extração do PDF inteiro.

---

## 3. Fluxo Operacional em 6 Fases (Malha Fechada)

### Fase 1 — Reconhecimento Forense do PDF (Somente Leitura)
Antes de escrever uma única linha do gerador, coletar telemetria real:
1. **Metadados e proveniência:** Producer/Creator (ex.: `calibre`, `InDesign`, `pdfTeX`), número de páginas, dimensões (`MediaBox`), fontes embutidas (verificar se existe fonte *monospace* real ou se tudo usa serifada).
2. **Inventário de imagens por hash MD5:** Usar `page.get_image_info(xrefs=True)` + `doc.extract_image(xref)`. Comparar `total_refs` vs. `unique_md5`. **Qualquer duplicata entre páginas distintas é suspeita imediata** (pode ser ícone repetido legitimamente — ex.: *checkmark* — **ou** figura substituída erroneamente por outra!).
3. **Integridade do Sumário e Links Internos:** Ler `doc.get_toc()` e `page.get_links()`. PDFs do Calibre frequentemente têm `toc` quebrado (1 entrada `index → p.2`), enquanto os links internos reais do sumário impresso e notas de rodapé continuam válidos com coordenadas `(source_page, source_bbox, target_page, target_y)`.
4. **Detecção de perda de indentação:** Contar linhas com `>= 2` espaços iniciais ou `\t` e cruzar com linhas iniciadas por palavras-chave compostas (`if `, `elif `, `else:`, `for `, `while `, `def `, `try:`, `except`, `finally:`, `return`). Se `leading_spaces == 0`, assumir **achatamento global de código**.
5. **Perfil geométrico:** Medir histograma de `x0` e `dy` para classificar prosa (`x0` primeira linha vs. continuação), código (uma linha por `<p>`, `dy` maior), *callouts* (`Nota`/`Dica`/`Objetivos`/`Observação`) e legendas em caixa.

### Fase 2 — Extração Estruturada para IR (`extract_pdf.py`)
Gerar um JSON intermediário (`pages_ir.json`) preservando coordenadas exatas `[x0, y0, x1, y1]`:
- **Agrupamento de spans por baseline:** Ordenar spans pelo centro vertical `yc`, usando tolerância diferenciada para `sup`/`sub` (fontes menores deslocadas verticalmente).
- **Retângulos preenchidos (tabelas e blocos sombreados):**
  - Deduplicar retângulos idênticos por `bbox` arredondado, mantendo o preenchimento mais escuro/superior (muitos conversores desenham preenchimento tanto no `<tr>` quanto no `<td>`, dobrando falsamente `ncols`).
  - Agrupar por bandas horizontais e **mesclar linhas alternadas cinza/branco** quando a sobreposição horizontal for `>= 85%` sem legenda ou prosa interveniente.
- **Caixas com borda fina preta:** Detectar linhas horizontais + verticais pareadas e também caixas *abertas* (quebradas entre rodapé de uma página e topo da próxima) para posterior fusão automática.
- **Deduplicação de imagens:** Extrair cada imagem única uma única vez (`img_NNN_pPPP.ext`), mas registrar **todas** as ocorrências `(bbox, asset, md5, is_duplicate)`.
- **Links:** Separar links de sumário dos links de notas de rodapé (`fn_links`).

### Fase 3 — Auditoria de Anomalias e Catálogo de Corrupção
Executar varreduras automáticas + inspeção visual seletiva (`fitz.Page.get_pixmap(clip=..., dpi=130..150)`) antes de gerar o EPUB. **Checklist obrigatório de anomalias reais:**

| Classe de Falha | Como Detectar | Mitigação Obrigatória |
|---|---|---|
| **Capa duplicada** | `p.1` e `p.2` ambas são full-page image | Usar `p.1` como `cover-image`; omitir `p.2` e registrar no relatório |
| **Imagem duplicada errada** | Mesmo MD5 em duas `Figura X.Y` distintas | Renderizar ambas em PNG; reconstruir a corrompida em HTML/CSS fiel ao padrão visual das figuras vizinhas + `[Nota]` |
| **Fórmula rasterizada corrompida** | Imagens pequenas em lista de exercícios/tabelas | Ler imagem em alta resolução e **validar numericamente** contra exemplos/tabelas do próprio livro antes de reescrever em HTML/CSS + `[Nota de errata]` |
| **Código embutido como imagem** | Imagem retangular dentro de listagem de código | Inspecionar visualmente, transcrever com exatidão e fundir no `<pre><code>` adjacente + `[Nota]` |
| **Diagramas/figuras trocados** | Inspeção visual de tabelas com imagens (ex.: diagramas de Venn) | Cruzar imagem vs. rótulo matemático/técnico; corrigir posição + `[Nota de errata]` |
| **Ícones rasterizados em tabelas** | Mesmo MD5 repetido dezenas de vezes dentro de `<table>` (ex.: `✓`, `↓`, `↑`) | Substituir por Unicode nativo para nitidez em E-Ink e Modo Escuro |
| **Texto cortado na margem direita** | String truncada em célula (ex.: `SalLiqu` sem `;`) | Cruzar com especificação em páginas vizinhas; restaurar literal + `[Nota]` |
| **Linhas brancas fora da grade** | Varrer linhas não-tabeladas com `gap <= 28pt` abaixo/acima de cada tabela | Capturar no `table_overrides.py` (evita perda silenciosa da última linha ou linha de transição entre páginas) |
| **Cabeçalhos fantasmas** | Tabela com `rows` totalmente vazias no topo/rodapé de página | Suprimir via regra `(page, y_min, y_max, ("table",))` |
| **Tabelas partidas entre páginas** | Tabela no rodapé de `p` e continuação no topo de `p+1` | Unificar em única `<table>` sem duplicar `<thead>` intermediário |
| **Nota de rodapé em linha própria** | Span numérico pequeno (`size <= 10.5pt`) flutuando ~5pt acima da baseline | Suprimir linha isolada e injetar `<a epub:type="noteref">` na palavra exata + `<aside epub:type="footnote">` com backlink |
| **Subtítulos sem negrito** | Linhas curtas `^\d+\.\d+\.\d+(\.\d+)*\s+[A-Za-z]` com `bold=False` | Promover para `<h3>` e impedir junção ao parágrafo anterior |

### Fase 4 — Reconstrução de Código e Indentação (`code_fixes.py`)
1. **Corte rigoroso de prosa vazada:** Interromper blocos de código assim que a geometria retornar à prosa (`dy` compatível com parágrafo, `x0` de continuação `72.0–75.5pt`, título `Exemplo`/`Exercício`/`Quadro`/`Figura`).
2. **Normalização segura (somente dentro de `<pre><code>`):**
   - Aspas tipográficas `“ ” ‘ ’` → ASCII `" '`.
   - Travessões `– − —` → `-` **apenas fora de strings literais**.
   - **Nunca** aplicar essas trocas em prosa editorial.
3. **Indentação explícita + AST não basta sozinho:**
   - Um indentador baseado em pilha acerta `:` e `elif`/`else`/`except`/`finally`/`def`, mas **não sabe onde blocos Python terminam semanticamente** (ex.: `print("Fim")` ou `i += 1` ou `meio = (ini+fim)//2` fora do `else:`).
   - Revisar visualmente **todos** os blocos compostos e gravar o vetor exato `list[int]` (nível × 4 espaços) em `CODE_SPECS`.
   - **Invariante de casamento em build:** Exigir `assert len(run) == len(spec["indents"])` e correspondência exata `(page, first_line_prefix)`. Se falhar, interromper o build (zero casamento silencioso).
4. **Validação em duas camadas:**
   - **Sintática:** `ast.parse()` em todo bloco executável. Blocos de pseudocódigo, sessões REPL `>>>`, demonstrações intencionais de `SyntaxError` ou bugs originais preservados recebem `skip_ast: True` + `note` + `errata_title`.
   - **Semântica (heurística de suspeitos):** Sinalizar `return`/`break`/`continue` seguidos de linha no mesmo nível de indentação, `close()`/`Fim do Programa` indentados dentro de laços sem `def`, e auditar manualmente atualizações de índice (`i += 1`, `meio = ...`) em laços aninhados.

### Fase 5 — Empacotamento EPUB 3 Compatível com Kindle (`build_epub.py`)
Contrato obrigatório do pacote:
- **ZIP:** `mimetype` como **1ª entrada**, sem compressão (`ZIP_STORED`), bytes exatos `b"application/epub+zip"`.
- **Metadados `OEBPS/content.opf`:** EPUB `3.0`, UUID determinístico, `dc:language` (`pt-BR`), `dc:title`, `dc:creator`, `dc:publisher`, `dc:date`, ISBN (`urn:isbn:...`), `dcterms:modified` em UTC ISO-8601, `properties="cover-image"` na capa (EPUB 3) **e** `<meta name="cover" content="..."/>` (retrocompatibilidade Kindle KF8).
- **Navegação tripla:** `nav.xhtml` (EPUB 3 `toc` + `landmarks` `cover`/`toc`/`bodymatter`), `toc.ncx` (retrocompatibilidade Kindle) e `toc.xhtml` (sumário visível no fluxo). **Nunca** emitir `<ol>` vazio em entradas L1 sem filhos L2.
- **XHTML5 estrito (XML bem-formado):**
  - **Proibido usar entidades HTML nomeadas** (`&nbsp;`, `&minus;`, `&radic;`, `&darr;`, `&uarr;`). Usar exclusivamente UTF-8 direto ou entidades numéricas XML (`&#160;`) e as 5 entidades XML nativas (`&lt;`, `&gt;`, `&amp;`, `&quot;`, `&apos;`).
  - **Proibido colocar `<p>` dentro de `<figure>`** — `<figure>` aceita apenas `<figcaption>` como legenda; notas editoriais (`<p class="editorial-note">`) ficam *após* `</figure>`.
  - Todo `<table>` em `raw_html_cells=True` deve escapar `<`, `>` e `&` literais (`&lt;=`, `&gt;=`).
- **CSS E-Ink & Modo Escuro (`book.css`):**
  - `*, *::before, *::after { box-sizing: border-box; }` (previne overflow lateral por `width: 100% + padding`).
  - **Nunca** fixar `background: white; color: black;` no `body` (quebra inversão de Modo Escuro no Kindle). Usar `currentColor` e `rgba(128, 128, 128, alpha)` em bordas e sombreados.
  - Blocos `<pre>` com `white-space: pre-wrap; word-wrap: break-word; overflow-x: auto;` e fonte monoespaçada compacta (~`0.74em`).
  - Tabelas numéricas alinhadas à direita; cabeçalhos com `break-after: avoid;`.
- **Notas bidirecionais:** `<a id="fnref-N" epub:type="noteref" href="#fn-N">` ↔ `<aside id="fn-N" epub:type="footnote">...<a href="#fnref-N">↩</a></aside>`.

### Fase 6 — Auditoria Multi-Camada + Inspeção Visual (`audit_epub.py`)
Nenhum EPUB é considerado pronto sem passar nos **5 portões** abaixo até `Exit Code 0`:

1. **Portão Estrutural XML/ZIP:** `mimetype` válido + `lxml.etree.fromstring()` em **100%** dos `.xhtml`, `.opf`, `.ncx`, `.xml`.
2. **Portão Oficial W3C (`EPUBCheck`):** Executar `java -jar epubcheck.jar <arquivo.epub>` até **`0 erros fatais / 0 erros / 0 advertências`**.
3. **Portão de Integridade de Referências e Mídia:**
   - `0` links relativos ou fragmentos `#id` quebrados (`nav.xhtml`, `toc.ncx`, `toc.xhtml`, notas de rodapé).
   - Equação fechada de mídia: `únicas_extraídas == empacotadas + substituídas_ou_omitidas_justificadas` (`0` sem prestação de contas).
   - `0` tabelas vazias/fantasmas, `0` legendas duplicadas no mesmo capítulo, `0` aspas tipográficas em `<pre><code>`, `0` linhas de prosa vazadas em código.
4. **Portão de Cobertura de Tokens (PDF vs. EPUB):**
   - Extrair texto do EPUB usando `" ".join(t.strip() for t in body.itertext() if t.strip())` (nunca `"".join(...)`, que cola células adjacentes e falsifica tokens ausentes).
   - Separar `<p class="editorial-note">` e `erratas.xhtml` do corpo original antes de medir cobertura.
   - **Investigar qualquer token ausente recorrente (`count >= 3`)**: em auditoria real, esse sinal captura tabelas parafraseadas/truncadas e linhas perdidas em quebras de página.
   - Meta recomendada: cobertura de tokens `>= 99,5%` com todo delta explicado explicitamente no `RELATORIO_AUDITORIA_EPUB.md`.
5. **Portão Visual em Viewport Kindle (`~600×900`):**
   - Servir `OEBPS/` localmente em `127.0.0.1` e inspecionar capa, sumário, fórmulas reconstruídas, figuras reconstruídas, tabelas com imagens/Unicode, tabelas largas críticas e listagens multi-função.
   - Critérios de aprovação: `0` erros de console, `0` requisições HTTP falhas, `0` `<img>` com `naturalWidth === 0` e **`scrollWidth <= clientWidth` (`0` overflow horizontal)**.
   - Encerrar o servidor local efêmero imediatamente após o QA.

---

## 4. Invariantes e Armadilhas Conhecidas (Não Regredir)

- **Nunca confiar só em `ast.parse()` para indentação:** Código semanticamente quebrado (ex.: atualizar `meio` apenas no ramo `else:` de uma busca binária) passa no parser sintático sem erro.
- **Nunca confiar só em nomes de arquivo ou metadados para imagens:** Verificar visualmente duplicatas MD5 e pares em tabelas de conjuntos/diagramas.
- **Sempre inspecionar *seams* entre páginas:** Rodapé `p` e topo `p+1` concentram 80% das perdas silenciosas (linhas brancas fora da grade, legendas partidas, cabeçalhos fantasmas).
- **PowerShell (Windows):** Não usar `&&`/`||` nem utilitários POSIX (`head`, `tail`, `grep`); passar Python inline via here-string de aspas simples (`@' ... '@ | python -`) para evitar erros de escape/redirecionamento com `>>>`.
- **Regra de Backtracking:** Se uma heurística falhar por **2 iterações consecutivas** acumulando remendos frágeis, parar, reverter apenas as edições da tentativa (nunca `git reset --hard` cego) e substituir por *override* declarativo limpo.

---

## 5. Benchmark de Referência (Execução Real — Livro Técnico de 455 Páginas)

Resultados obtidos aplicando integralmente este protocolo em um PDF de programação Python 3 gerado por Calibre (`455 pp.`, `7,36 MB`, sem fonte monospace, indentação globalmente zerada e múltiplas corrupções de imagem/tabela):

| Métrica | Resultado Verificado |
|---|---|
| Validação W3C `EPUBCheck v5.4.0` | `0` fatais / `0` erros / `0` advertências / `0` informações |
| Cobertura de tokens (`pp. 3–455`) | **`99,92%`** (`61` tokens de delta explicados) |
| Blocos compostos indentados + casados | **`109 / 109`** (`ast.parse`: `94` OK, `15` demo/REPL/errata, `0` falhas) |
| Aspas tipográficas / prosa vazada em `<pre>` | `0` / `0` |
| Inventário de imagens (MD5) | **`149 / 149`** contabilizadas (`135` empacotadas + `14` substituídas/omitidas) |
| Âncoras do Sumário resolvidas | **`49 / 49`** (`nav.xhtml`, `toc.ncx`, `toc.xhtml`) |
| Notas de rodapé bidirecionais | **`3 / 3`** definições e referências |
| Links quebrados / tabelas vazias / legendas duplicadas | `0` / `0` / `0` |
| QA visual (`600×900`) | `0` console errors, `0` imagens quebradas, `0` overflow horizontal (`585px === 585px`) |

**Corrupções silenciosas do PDF original capturadas *exclusivamente* graças a este protocolo:**
1. Imagem de `Figura 3.4` (`and`, p. 76) era duplicata byte-a-byte da `Figura 2.2` (p. 36) → reconstruída em HTML/CSS com saídas verificadas em Python 3.12.
2. Imagem da fórmula `8.e` (p. 67) estava truncada sem parênteses/subscritos → corrigida para distância euclidiana e validada numericamente nos 6 casos de teste do Exercício 9.
3. Diagramas de Venn de **União (`a | b`)** e **Diferença simétrica (`a ^ b`)** (p. 242) estavam invertidos entre si → corrigidos com nota de errata.
4. Cabeçalho `SalLiquido;` (p. 309) estava cortado na margem direita como `SalLiqu` → restaurado conforme especificação da p. 310.
5. `26` ícones rasterizados de confirmação no `Quadro 7.1` (p. 286) não apareciam como texto no IR → convertidos para Unicode `✓`.
6. Auditoria de `top_missing_ge3` detectou paráfrase indevida em um override manual (`Quadro 8.2`, p. 328) → restaurado 100% verbatim.
7. QA visual em `600×900` detectou `12px` de overflow em `.formula-row` (`content-box`) e 13 subtítulos de 4º nível sem negrito colados em parágrafos → ambos corrigidos e revalidados.

---

## 6. Estrutura Recomendada para Publicação no GitHub

```text
repo/
├── AGENTS.md                 # Este protocolo de engenharia de agentes
├── README.md                 # Visão geral, caso de estudo e métricas do benchmark
├── .gitignore                # Ignora *.pdf, *.epub, scratch/, __pycache__/, .venv/
├── pipeline/                 # Código modular (extract, parse, overrides, code_fixes, build, audit)
├── fixtures/                 # Mini-PDF sintético (sem copyright) para CI/testes automatizados
└── docs/
    └── RELATORIO_EXEMPLO.md  # Relatório de auditoria anonimizado/métrico
```

> **Checklist pré-commit em repositório público:** Confirmar que nenhum PDF/EPUB protegido por direitos autorais nem caminhos pessoais absolutos/usuário local estejam versionados. Parametrizar `PDF_PATH`, `OUT_DIR` e `EPUBCHECK_JAR` via argumentos CLI ou variáveis de ambiente antes do push.
