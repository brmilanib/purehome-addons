ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-debian:trixie
FROM ${BUILD_FROM}

# 1.8.0: Debian (e não Alpine) porque o motor do modelo de voz (onnxruntime) não existe para Alpine.
# O trixie traz o Python 3.13 pelo apt; as dependências ficam num venv próprio.
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

# Modelo de voz (assinatura de locutor): WeSpeaker ResNet34 treinado no VoxCeleb, licença Apache-2.0, do release
# k2-fsa/sherpa-onnx (espelho do mantenedor no Hugging Face, num commit fixo: o release do GitHub foi republicado em
# 07/12/2026 com outro arquivo). Não fica no repositório; URL e hash fixos, o build falha se o arquivo mudar.
ARG MODELO_VOZ_URL=https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/a8055d6daef723a6a4ecf4de233708575bf4994f/wespeaker_en_voxceleb_resnet34.onnx
ARG MODELO_VOZ_SHA256=5ef208a9da1453335308a6b6f4e6dfbd7e183a38b604de0a57664f45d257fe94
RUN mkdir -p /opt/purehome/modelos \
    && curl -fsSL --retry 3 -o /opt/purehome/modelos/voz.onnx "${MODELO_VOZ_URL}" \
    && echo "${MODELO_VOZ_SHA256}  /opt/purehome/modelos/voz.onnx" | sha256sum -c -

COPY agent /opt/purehome/agent
COPY integracao /opt/purehome/integracao
COPY run.sh /run.sh
RUN chmod a+x /run.sh

WORKDIR /opt/purehome
CMD [ "/run.sh" ]
