---
description: Planear uma alteração neste projeto: ler a spec, verificar se é preciso um ADR novo ou revisto, e só depois escrever código. ESPERAR confirmação do utilizador.
---

# Comando de Planeamento

Criar um plano antes de escrever qualquer código. Neste projeto a spec é a fonte de verdade e os ADRs registam cada desvio — código que contradiga um ADR sem o revisar é um erro, mesmo que funcione.

## Processo

1. **Ler a spec** — `docs/specs/spec-plex-pendentes.md`, na secção relevante. Ler também `docs/specs/correcoes-aplicadas.md`: as correções C1 a C10 e os achados A1 a A26 sobrepõem-se ao texto original da spec e são o ground truth efetivo.
2. **Reformular o requisito** — dizer em palavras próprias o que muda, e citar o número da secção da spec e o número do critério de aceitação de §9 que fica afetado.
3. **Verificar a fronteira dos ADRs** — percorrer `docs/decisions/` e classificar a alteração:
   - **coberta por um ADR existente** → citar o ADR e seguir
   - **contradiz um ADR existente** → o ADR tem de ser revisto ou superseded **antes** do código; escrever a proposta de novo `## Estado` e as `## Consequências` alteradas
   - **decisão nova de arquitetura** → é preciso um `adr-NNN-slug.md` novo, com o próximo número livre e nunca reutilizando um número
   - **detalhe de implementação sem decisão** → sem ADR, seguir
   Decisões que **sempre** exigem ADR: mudar de biblioteca ou de versão fixada, acrescentar uma dependência, introduzir estado persistente, mudar a estratégia de emparelhamento, mudar a estratégia de escolha do episódio, mudar de reconciliação in loco para outra coisa, mudar a política de erros.
4. **Verificar afirmações sobre a API** — qualquer passo que dependa do comportamento do `plexapi` passa pelo agente `plexapi-verifier` e cita `ficheiro:linha`. Nunca planear a partir de memória sobre esta API: já falhou antes.
5. **Verificar o impacto nas invariantes** — passar a alteração pela lista de `.claude/rules/plex-api.md` e dizer explicitamente que nenhuma é violada, ou qual é e porquê.
6. **Criar o plano por passos** — fases ordenadas, cada uma com o ficheiro concreto e o teste que a prova. Ciclo TDD obrigatório: teste que falha primeiro.
7. **Esperar confirmação** — é OBRIGATÓRIO ter aprovação explícita antes de tocar em código.

## Output Format

```
# Plano: [Nome da alteração]

## Requisito
[2-3 frases] — spec §X, critério de aceitação N

## Impacto nos ADRs
- ADR-NNN — [cobre / contradiz / nao aplicavel]: [porque]
- ADR novo necessario: [SIM adr-NNN-slug / NAO]

## Invariantes verificadas
- [invariante de plex-api.md] — [preservada / afetada: porque]

## Afirmacoes sobre a API a verificar
- [afirmacao] → verificar em [ficheiro provavel]

## Fases

### Fase 1: [Nome]
- [ ] Teste que falha: [ficheiro] — [o que assere]
- [ ] Implementacao: [ficheiro] — [o que muda]

### Fase 2: [Nome]
- [ ] ...

## Documentacao a atualizar
- [ ] docs/specs/correcoes-aplicadas.md — [se a alteracao divergir da spec]
- [ ] docs/decisions/adr-NNN-slug.md — [se houver decisao nova]
- [ ] README.md / docs/project/*.md — [se mudar configuracao ou operacao]

## Riscos
- ALTO/MEDIO/BAIXO: [descricao]

## Complexidade estimada: [ALTA/MEDIA/BAIXA]

**A ESPERAR CONFIRMACAO**: seguir com este plano? (sim/nao/alterar)
```

## Importante

- **NUNCA** escrever código antes da confirmação do utilizador
- **NUNCA** editar `docs/specs/spec-plex-pendentes.md` — as divergências vão para `docs/specs/correcoes-aplicadas.md`
- Os ADRs não são renumerados nem reescritos retroativamente: um ADR errado é superseded por um novo
- Os testes são obrigatórios — cada fase inclui a tarefa de teste

## Argumentos

$ARGUMENTS — descrever a alteração a planear
