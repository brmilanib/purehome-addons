"""Previsão do tempo pela entidade `weather` do Home Assistant (ex.: met.no, que é grátis e vem no HA)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .ha import HACore, HAErro

QUANDO = ("agora", "hoje", "amanha", "proximos_dias")
DIAS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

# condições padrão do HA (https://www.home-assistant.io/integrations/weather/) em português falado
CONDICOES = {
    "clear-night": "céu limpo", "cloudy": "nublado", "exceptional": "tempo fora do comum", "fog": "neblina",
    "hail": "granizo", "lightning": "raios", "lightning-rainy": "chuva com raios", "partlycloudy": "parcialmente nublado",
    "pouring": "chuva forte", "rainy": "chuva", "snowy": "neve", "snowy-rainy": "chuva com neve", "sunny": "sol",
    "windy": "vento forte", "windy-variant": "vento forte com nuvens",
}

SEM_ENTIDADE = ("SEM PREVISÃO NESTA CASA: o Home Assistant não tem nenhuma integração de clima. Não diga apenas que não "
                "tem acesso: explique que falta instalar a integração Met.no, que é grátis, em Configurações, "
                "Dispositivos e serviços, Adicionar integração, Met.no. Exemplo: 'Ainda não tenho a previsão do tempo "
                "aqui. Peça para instalar a integração Met.no no Home Assistant; é grátis e leva um minuto.'")


class SemPrevisao(HAErro):
    """A casa não tem entidade weather (resposta normal para o modelo, não um erro de sistema)."""


def _condicao(c: Any) -> str:
    return CONDICOES.get(str(c or ""), str(c or "desconhecida"))


def _num(v: Any) -> float | int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return round(v) if abs(v) >= 1 or v == 0 else round(v, 1)


def _data_local(texto: Any, fuso: Any) -> datetime | None:
    """Data da previsão (ISO, em geral UTC) no fuso da casa (o do `agora`)."""
    try:
        d = datetime.fromisoformat(str(texto).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone(fuso) if d.tzinfo else d.replace(tzinfo=fuso)


def nome_do_dia(d: date, hoje: date) -> str:
    if d == hoje:
        return "hoje"
    if d == hoje + timedelta(days=1):
        return "amanhã"
    return f"{DIAS[d.weekday()]}, dia {d.day}"


class Clima:
    def __init__(self, ha: HACore, entidade: str = "") -> None:
        self.ha = ha
        self.entidade = entidade.strip()
        self._achada = ""  # entidade descoberta na primeira vez; depois lê só ela (GET /states/<id>)

    async def _escolher(self) -> dict[str, Any]:
        """Estado da entidade weather: a configurada ou, se vazia, a da casa (forecast_home/casa) ou a primeira."""
        if self.entidade:
            e = await self.ha.estado(self.entidade)
            if e is None:
                raise HAErro(f"Não achei a entidade de clima {self.entidade} no Home Assistant. Confira a opção "
                             "'Entidade de clima' do add-on.")
            return e
        if self._achada:
            e = await self.ha.estado(self._achada)
            if e is not None:
                return e
            self._achada = ""  # removida ou renomeada: procura de novo
        climas = [e for e in await self.ha.estados() if str(e.get("entity_id", "")).startswith("weather.")]
        if not climas:
            raise SemPrevisao(SEM_ENTIDADE)
        escolhida = next((e for e in climas if any(p in e["entity_id"] for p in ("home", "casa"))), climas[0])
        self._achada = escolhida["entity_id"]
        return escolhida

    async def _previsao(self, entidade: str, tipo: str) -> list[dict[str, Any]]:
        try:
            resp = await self.ha.servico("weather", "get_forecasts", {"entity_id": entidade, "type": tipo},
                                         resposta=True)
        except HAErro:
            return []  # nem toda integração tem previsão por hora
        return list((((resp or {}).get("service_response") or {}).get(entidade) or {}).get("forecast") or [])

    async def prever(self, quando: str, agora: datetime | None = None) -> dict[str, Any]:
        quando = quando if quando in QUANDO else "hoje"
        agora = agora or datetime.now().astimezone()
        hoje = agora.date()
        estado = await self._escolher()
        ent, at = estado["entity_id"], estado.get("attributes") or {}
        unidade = str(at.get("temperature_unit") or "°C")
        out: dict[str, Any] = {"local": str(at.get("friendly_name") or ent), "unidade": unidade}
        if quando in ("agora", "hoje"):
            out["agora"] = {k: v for k, v in {
                "condicao": _condicao(estado.get("state")),
                "temperatura": _num(at.get("temperature")),
                "sensacao": _num(at.get("apparent_temperature")),
                "umidade_pct": _num(at.get("humidity")),
                "vento": _num(at.get("wind_speed")),
                "unidade_vento": at.get("wind_speed_unit"),
            }.items() if v is not None}
            horas = []
            for f in await self._previsao(ent, "hourly"):
                t = _data_local(f.get("datetime"), agora.tzinfo)
                if t is None or t < agora - timedelta(hours=1):
                    continue
                if (quando == "agora" and len(horas) >= 6) or (quando == "hoje" and t.date() != hoje):
                    break
                horas.append({k: v for k, v in {
                    "hora": f"{t:%H}h", "condicao": _condicao(f.get("condition")),
                    "temperatura": _num(f.get("temperature")),
                    "chance_chuva_pct": _num(f.get("precipitation_probability")),
                }.items() if v is not None})
            if horas:
                out["proximas_horas"] = horas[::2] if len(horas) > 8 else horas
        if quando != "agora":
            dias = []
            for f in await self._previsao(ent, "daily"):
                t = _data_local(f.get("datetime"), agora.tzinfo)
                if t is None or t.date() < hoje:
                    continue
                if quando == "hoje" and t.date() != hoje:
                    continue
                if quando == "amanha" and t.date() != hoje + timedelta(days=1):
                    continue
                dias.append({k: v for k, v in {
                    "dia": nome_do_dia(t.date(), hoje), "condicao": _condicao(f.get("condition")),
                    "maxima": _num(f.get("temperature")), "minima": _num(f.get("templow")),
                    "chance_chuva_pct": _num(f.get("precipitation_probability")),
                    "chuva_mm": _num(f.get("precipitation")),
                }.items() if v is not None})
                if len(dias) >= 5:
                    break
            if dias:
                out["dias"] = dias
            elif quando == "amanha":
                out["aviso"] = "A previsão de amanhã não está disponível nesta integração."
        return out
