{{- define "taxi.metadata" -}}
labels:
  app: {{ .name | quote }}
  taxi.local/role: {{ .kind | quote }}
  taxi.local/release: {{ .release | quote }}
  taxi.local/owner: {{ .owner | quote }}
annotations:
  taxi.local/runbook: {{ .runbook | quote }}
  taxi.local/telemetry: {{ .telemetry | toJson | quote }}
  taxi.local/model-sha256: {{ .model.sha256 | quote }}
{{- end -}}

{{- define "taxi.pod" -}}
serviceAccountName: taxi-runtime
automountServiceAccountToken: false
enableServiceLinks: false
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  seccompProfile: {type: RuntimeDefault}
  {{- if .dataClaim }}
  fsGroup: 10001
  {{- end }}
{{- end -}}

{{- define "taxi.container" -}}
name: {{ .name | quote }}
image: {{ printf "%s@%s" .repository .digest | quote }}
imagePullPolicy: IfNotPresent
securityContext:
  allowPrivilegeEscalation: false
  capabilities: {drop: [ALL]}
env:
  - {name: TAXI_RELEASE, value: {{ .digest | quote }}}
  - {name: TAXI_EXPECTED_MODEL, value: {{ .model | toJson | quote }}}
  {{- range $env, $ref := .secretRefs }}
  - name: {{ $env | quote }}
    valueFrom:
      secretKeyRef:
        name: {{ $ref.name | quote }}
        key: {{ $ref.key | quote }}
        optional: false
  {{- end }}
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
