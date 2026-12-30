{{- define "taxi.metadata" -}}
labels:
  app: {{ .name | quote }}
  taxi.local/release: {{ .release | quote }}
  taxi.local/owner: {{ .owner | quote }}
annotations:
  taxi.local/runbook: {{ .runbook | quote }}
  taxi.local/telemetry: {{ .telemetry | toJson | quote }}
  taxi.local/model-sha256: {{ .model.sha256 | quote }}
{{- end -}}

{{- define "taxi.container" -}}
name: {{ .name | quote }}
image: {{ printf "%s@%s" .repository .digest | quote }}
imagePullPolicy: IfNotPresent
env:
  - {name: TAXI_RELEASE, value: {{ .digest | quote }}}
  - {name: TAXI_EXPECTED_MODEL, value: {{ .model | toJson | quote }}}
  {{- if eq .kind "online" }}
  - {name: OPENBLAS_NUM_THREADS, value: "1"}
  - {name: MLFLOW_DISABLE_TELEMETRY, value: "true"}
  {{- end }}
resources:
  {{- range $key, $value := .resources }}
  {{ $key }}:
    cpu: {{ $value.cpuMillis | int }}m
    memory: {{ $value.memoryMiB | int }}Mi
  {{- end }}
{{- end -}}
