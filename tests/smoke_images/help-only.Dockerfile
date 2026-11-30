# The slim image whose default command prints its help text and exits.
ARG BASE
FROM ${BASE}
CMD ["dmf-audit-owner", "--help"]
