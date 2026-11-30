# The slim image whose default command points at a record directory it can't use. Only the
# configuration changes: the packages and the entry point are the image's own.
ARG BASE
FROM ${BASE}
CMD ["dmf-audit-owner", "--directory", "/etc/hostname/records"]
