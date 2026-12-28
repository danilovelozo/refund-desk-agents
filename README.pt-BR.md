# Mesa de reembolso com agentes

[Read in English](README.md)

Um time pequeno de agentes de IA que lê pedidos de reembolso e propõe o que fazer. As regras de
dinheiro ficam em código, uma pessoa aprova cada resultado, e os testes de avaliação (evals)
comparam o time com um agente sozinho.

A loja, os clientes e a política são inventados.

```
pedido -> investigador -> decisor -> guarda -> revisor -> pessoa -> execução
(texto)     (agente)      (agente)  (código)  (agente)   (aprova)   (código)
```

## Veja em um minuto, sem chave de API

```bash
git clone https://github.com/danilovelozo/refund-desk-agents && cd refund-desk-agents
python -m venv .venv && source .venv/bin/activate   # Python 3.11 ou mais novo
pip install -e ".[dev]"
refund-desk demo
pytest
```

A demonstração usa respostas escritas à mão, e avisa isso. O que está em volta é o código real:
a máquina de estados, a guarda recusando uma proposta errada, o revisor devolvendo outra, a
aprovação e um clique duplo que paga uma vez só.

## Rode com um modelo real

```bash
export ANTHROPIC_API_KEY=...
refund-desk run src/refund_desk/data/example-request.json
refund-desk approve R-0001 --by ana --proposal <o código que ele mostrou>
refund-desk show R-0001 --log
```

## O que abrir

O código e os documentos estão em inglês.

| Para ver | Abra |
|---|---|
| O que ele precisa fazer, escrito antes do código | [especificação](specs/001-refund-desk/spec.md) e [política](src/refund_desk/policy.md) |
| O laço do agente, à mão: ferramentas, erros, limites | [agent.py](src/refund_desk/agent.py) |
| O fluxo, a aprovação, o pagamento | [desk.py](src/refund_desk/desk.py) |
| As regras que nenhum modelo contorna na conversa | [guard.py](src/refund_desk/guard.py) |
| Por que é assim, e o que isso custa | [registros de decisão](docs/adr) |
| Como os agentes são medidos | [evals](evals) |

## As decisões que importam

- **O agente julga, o código paga.** A proposta não tem campo de valor. O modelo aponta os itens
  do pedido, e o código calcula os centavos, inclusive o rateio do desconto.
  ([ADR 4](docs/adr/0004-the-model-picks-lines-code-computes-money.md))
- **Os agentes se dividem pelo que podem ver.** Quem decide sobre o dinheiro nunca vê o texto do
  cliente, então uma instrução escondida na mensagem não chega até ele.
  ([ADR 3](docs/adr/0003-split-agents-by-what-they-may-see.md))
- **A aprovação vale para uma proposta só.** Ela é conferida de novo na hora de pagar, porque um
  chargeback pode ter sido aberto no meio do caminho.
  ([ADR 5](docs/adr/0005-approval-is-tied-to-the-proposal.md))
- **O time precisa merecer o lugar.** Três agentes custam mais que um. Os evals existem para
  mostrar se isso compensa. ([ADR 6](docs/adr/0006-grade-the-outcome.md))

## Resultados

**Com modelo de linguagem: ainda não medido.** O executor está pronto, e nenhum número aparece
antes de ele rodar. `python -m evals.run --runs 3` passa 27 casos por três desenhos, `team`,
`team_no_review` e `solo`, e grava um relatório com data, modelo, número de execuções, custo e
cada falha.

**Sem modelo, uma coisa dá para medir com exatidão:** o que as regras em código barram sozinhas.
`python -m evals.guard_only` tenta todo reembolso que uma proposta consegue expressar, como se
todos os agentes errassem. Em 10 dos 27 casos, nenhum pagamento a mais passa. Nos outros 17, um
poderia passar, por exemplo chamando de "danificado" o que é desistência. Ali o revisor e a
pessoa são a única barreira, e é por isso que eles existem.

## Limites

- Os 27 casos foram escritos para este projeto. Eles acusam regressão. Não preveem a taxa de
  erro com clientes reais.
- Não há meio de pagamento, transportadora nem login de verdade. O nome de quem aprova é aceito
  como informado.
- O tom da resposta ao cliente não é avaliado.
- Injeção de prompt é coberta por dois casos e pelo desenho. Isso não é garantia.

## MCP

As consultas também ficam disponíveis para qualquer cliente MCP, só para leitura e para um
cliente da loja por vez:

```bash
python -m refund_desk.mcp_server --customer C-101 --today 2026-11-20
```

## Como foi feito

Com apoio de IA. Danilo Velozo definiu o objetivo e a direção, e um assistente de programação com
IA redigiu a especificação, o código, os testes e este texto. Depois, uma revisão separada, também
com IA, tentou quebrar a primeira versão: achou, entre outras coisas, um jeito de pagar um
reembolso que uma pessoa tinha recusado. As correções e os testes delas estão no histórico de
commits.

Licença MIT.
