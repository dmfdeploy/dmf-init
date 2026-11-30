# The slim image whose default command exits with status 0 and serves nothing.
ARG BASE
FROM ${BASE}
CMD ["python", "-c", "pass"]
