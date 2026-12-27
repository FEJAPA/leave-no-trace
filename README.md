# Leave No Trace

Uma skill do Claude Code que tira de um arquivo, texto ou commit os rastros deixados por ferramentas de IA, sem mudar
o que o conteúdo faz ou diz. Funciona em português e inglês.

> **Licença: uso livre, sem modificação.** Você pode instalar e usar a skill, inclusive para trabalho, e os
> arquivos que limpar são seus. Modificar, copiar para outro projeto, redistribuir ou apresentar como seu exige
> permissão por escrito do dono. Veja a [LICENSE](LICENSE). Sugestões e pedidos de permissão: abra uma issue.

## O que ela faz

| O que encontra | O que faz |
|---|---|
| Linha ou comentário que é só assinatura de IA, e coautor com o endereço da própria ferramenta | remove com `--fix` |
| Caracteres invisíveis sem utilidade no lugar em que estão | remove com `--fix` e mostra a mensagem, se houver uma escondida |
| Assinatura no meio de uma frase, de uma string ou de um exemplo, resposta de chat esquecida, espaço para preencher, marca de citação e link copiado de um chat | aponta para você decidir |
| Nomes inventados que o Claude repete, como Kestrel e Meridian (`scripts/habits.py`) | aponta, nunca troca |

Reconhece assinaturas de Claude, Codex, ChatGPT, Copilot, Cursor, Gemini, Jules, Devin, Windsurf, Aider, Amp, OpenCode,
Cline, Kiro, Junie, Qwen, Kimi, Grok, DeepSeek e outras. Coautores humanos, licenças, acentos, emojis e strings do
código ficam como estão. Lê Word, PowerPoint e Excel, mas não os altera. Não lê PDF.

## Limites

- Um nome repetido é um hábito, não prova de que uma IA escreveu o texto. Não use a skill para acusar ninguém.
- A lista de nomes foi medida no Claude, com 325 respostas a 13 perguntas em inglês (dezembro de 2026).
- Se uma escola, revista ou empresa exige declarar o uso de IA, mantenha a declaração.

## Instalação

```bash
git clone https://github.com/FEJAPA/leave-no-trace "$HOME/.claude/skills/leave-no-trace"
```

Só precisa do Python 3.9 ou mais novo, sem instalar pacotes. Numa sessão nova do Claude Code, peça "tire os rastros de
IA destes arquivos" ou digite `/leave-no-trace`. Também dá para usar direto:

```bash
S="$HOME/.claude/skills/leave-no-trace/scripts"    # no PowerShell: $S="$HOME/..."
python "$S/scan.py" pasta/             # só mostra
python "$S/scan.py" pasta/ --fix       # remove o que é certo
python "$S/scan.py" --git origin/main..HEAD
python "$S/habits.py" pasta/
```

Rode na pasta do seu projeto: o `--git` lê os commits do repositório em que você está.

Testes, dentro da pasta da skill: `python -B -m unittest discover tests`.
