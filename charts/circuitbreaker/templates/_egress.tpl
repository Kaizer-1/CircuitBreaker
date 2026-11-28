{{/*
cb.egress: one component's outgoing connections (Phase 8, Kubernetes security). Each namespace denies all egress
by default (Terraform's environment module); this policy allows what the component needs and nothing else:

- DNS, to CoreDNS in kube-system (every component resolves Service names);
- `to`: components in the same namespace, by their app name, on their own port
  (cassandra 9042, postgres 5432, redpanda 9092 and its admin API 9644, every service 8000);
- `kubernetesApi`: the API server on 6443. A plain NetworkPolicy matches addresses, not names, and the API server's
  address is the kind node's, which can change when Docker restarts; in this cluster only the API server listens on
  6443, so the rule allows that port to any address;
- `extra`: rules written out in values (rendered with tpl), e.g. the SRE agent's Prometheus, Loki, Argo CD and the
  internet on 443.

Rendered only when global.egressPolicies is true (deploy/envs/<env>/global.yaml), so an environment turns it on in
one commit. Called as: include "cb.egress" (dict "root" . "name" "x" "selector" (dict ...) "to" (list ...))
*/}}
{{- define "cb.egress" -}}
{{- if ((.root.Values.global).egressPolicies) }}
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: {{ .name }}-egress
  labels: {app.kubernetes.io/part-of: circuitbreaker}
spec:
  podSelector:
    matchLabels:
      {{- toYaml .selector | nindent 6 }}
  policyTypes: [Egress]
  egress:
    - to:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: kube-system}}
          podSelector: {matchLabels: {k8s-app: kube-dns}}
      ports: [{port: 53, protocol: UDP}, {port: 53, protocol: TCP}]
    {{- $ports := dict "cassandra" (list 9042) "postgres" (list 5432) "redpanda" (list 9092 9644) }}
    {{- range .to }}
    - to: [{podSelector: {matchLabels: {app.kubernetes.io/name: {{ . }}}}}]
      ports:
        {{- range (get $ports . | default (list 8000)) }}
        - {port: {{ . }}, protocol: TCP}
        {{- end }}
    {{- end }}
    {{- if .kubernetesApi }}
    - to: [{ipBlock: {cidr: 0.0.0.0/0}}]
      ports: [{port: 6443, protocol: TCP}]
    {{- end }}
    {{- with .extra }}
    {{- tpl (toYaml .) $.root | nindent 4 }}
    {{- end }}
{{- end }}
{{- end }}
