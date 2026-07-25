# Documentação

Documentação do projeto **Plex Pendentes** — script Python que mantém uma playlist no Plex com o próximo episódio por ver de cada série da Watchlist do utilizador. A Watchlist é a entrada (somente-leitura), a playlist é a saída.

## Mapa

| Pasta                              | O que contém                                                                                      |
| ---------------------------------- | ------------------------------------------------------------------------------------------------- |
| [`architecture/`](./architecture/) | Visão geral do sistema, ciclo de reconciliação, diagramas de topologia e de sequência              |
| [`decisions/`](./decisions/)       | Architecture Decision Records (ADR-001 … ADR-008)                                                 |
| [`plans/`](./plans/)               | Plano de implementação tarefa a tarefa, com ciclo TDD e critérios de aceitação                     |
| [`project/`](./project/)           | Setup, contribuição, normas de código, runbook de operação                                        |
| [`specs/`](./specs/)               | Spec funcional (cópia fiel, corrigida) e registo das correções aplicadas ao original               |

## Começar por aqui

- Novo no repositório? → [`project/setup.md`](./project/setup.md) e depois [`project/contributing.md`](./project/contributing.md)
- Perceber o sistema? → [`architecture/overview.md`](./architecture/overview.md)
- Ver a topologia e os fluxos? → [`architecture/system-diagram.md`](./architecture/system-diagram.md)
- Implementar? → [`plans/2026-07-25-plex-pendentes-implementation-plan.md`](./plans/2026-07-25-plex-pendentes-implementation-plan.md)
- Escrever código? → [`project/coding-standards.md`](./project/coding-standards.md)
- O container está estranho? → [`project/operations.md`](./project/operations.md)
- Qual é o comportamento exigido? → [`specs/spec-plex-pendentes.md`](./specs/spec-plex-pendentes.md)
- O que mudou na spec? → [`specs/correcoes-aplicadas.md`](./specs/correcoes-aplicadas.md)
- Porque é que X foi decidido? → [`decisions/`](./decisions/)
