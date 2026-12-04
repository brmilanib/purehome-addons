"""Módulo Walter: agente de conversa da PureHome (Claude + ferramentas do Home Assistant + memória local).

O cérebro roda aqui no add-on. A integração custom `walter` (pasta integracao/walter) só cria a entidade
`conversation.walter` no Home Assistant, executa as ferramentas do Assist e repassa cada frase para cá.
"""
