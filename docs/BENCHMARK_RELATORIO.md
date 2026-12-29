# Benchmark Anonimizado — Livro Técnico de 455 Páginas

Resumo métrico da execução de referência do protocolo [`AGENTS.md`](../AGENTS.md) sobre um PDF técnico de programação Python 3 gerado por Calibre (`455` páginas, US Letter, `7,36 MB`, sem fonte monospace embutida e com indentação globalmente zerada). Nenhum trecho protegido por direitos autorais é reproduzido aqui.

## Métricas Finais Verificadas

| Portão / Métrica | Resultado |
|---|---|
| `EPUBCheck v5.4.0` (W3C EPUB 3.4) | `0` fatais / `0` erros / `0` advertências / `0` informações |
| Tamanho do EPUB final | `5,25 MB` |
| Estrutura ZIP (`mimetype`) | 1ª entrada, `ZIP_STORED`, `application/epub+zip` |
| Arquivos XML/XHTML/OPF/NCX bem-formados | `20 / 20` |
| Cobertura de tokens (`pp. 3–455`) | **`99,92%`** (`61` tokens de delta explicados) |
| Blocos compostos indentados e casados | **`109 / 109`** (`ast.parse`: `94` OK, `15` demo/REPL/errata, `0` falhas) |
| Aspas tipográficas residuais em `<pre>` | `0` |
| Prosa vazada detectada em `<pre>` | `0` |
| Inventário de imagens únicas (MD5) | **`149 / 149`** (`135` empacotadas + `14` substituídas/omitidas) |
| Âncoras do Sumário (`nav.xhtml`, `toc.ncx`, `toc.xhtml`) | **`49 / 49`** |
| Notas de rodapé bidirecionais (`noteref` ↔ `footnote`) | **`3 / 3`** |
| Links relativos / fragmentos quebrados | `0` |
| Tabelas vazias / legendas duplicadas | `0` / `0` |
| QA visual em viewport `600×900` | `0` console errors, `0` HTTP fails, `0` imagens quebradas, `0` overflow (`585px === 585px`) |

## Classes de Corrupção Silenciosa Capturadas

1. **Imagem duplicada errada (MD5):** figura de operador lógico era cópia byte-a-byte de outra figura 40 páginas antes → reconstruída em HTML/CSS com saídas validadas em Python 3.12.
2. **Fórmula rasterizada truncada:** imagem sem parênteses/subscritos → corrigida e verificada numericamente contra os 6 casos de teste do exercício seguinte.
3. **Diagramas conceituais invertidos em tabela:** duas imagens trocadas entre si → reposicionadas conforme definição matemática com nota de errata.
4. **Texto cortado na margem direita:** cabeçalho truncado em tabela CSV → restaurado conforme especificação da página seguinte.
5. **Ícones rasterizados invisíveis ao texto:** `26` confirmações em imagem dentro de tabela → convertidas para Unicode `✓` (e setas `↓`/`↑` em outra tabela).
6. **Paráfrase residual detectada por `top_missing`:** auditoria de frequência de tokens ausentes apontou divergência textual em um override manual → restaurado 100% verbatim.
7. **Overflow horizontal e hierarquia visual (`600×900`):** `12px` de overflow em bloco de fórmula (`content-box`) e `13` subtítulos de 4º nível sem negrito mesclados ao parágrafo → corrigidos e revalidados.
