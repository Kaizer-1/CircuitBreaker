{{/*
Pod Security "restricted" for the data stores and their init jobs (Phase 8, ADR-0022). The services set the same
in charts/circuitbreaker/charts/service/templates/deployment.yaml. Each image's own user runs from the start
(Cassandra and Postgres 999, Redpanda 101), the user their entrypoints switched to after starting as root; their
data was always owned by it, so nothing on disk changes.

On per environment with global.podSecurityRestricted (deploy/envs/<env>/global.yaml), because changing a data
store's pod template restarts it: staging first. Off, the templates render as before (Redpanda's fsGroup only).

  include "cb.restrictedPod" (dict "root" . "uid" 999 ["before" "fsGroup only"])
  include "cb.restrictedContainer" .
*/}}
{{- define "cb.restrictedPod" -}}
{{- if ((.root.Values.global).podSecurityRestricted) -}}
automountServiceAccountToken: false # no API token: a data store never calls Kubernetes (the RBAC audit)
securityContext:
  runAsNonRoot: true
  runAsUser: {{ .uid }}
  runAsGroup: {{ .uid }}
  fsGroup: {{ .uid }}
  seccompProfile: {type: RuntimeDefault}
{{- else if .before -}}
securityContext:
  fsGroup: {{ .uid }} # the image's redpanda user can write the volume
{{- end }}
{{- end }}
{{- define "cb.restrictedContainer" -}}
{{- if ((.Values.global).podSecurityRestricted) -}}
securityContext:
  allowPrivilegeEscalation: false
  capabilities: {drop: [ALL]}
{{- end }}
{{- end }}
