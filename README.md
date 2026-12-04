# Assistant vocal · elproduktor

Un assistant vocal en français, en temps réel, gratuit, qui tourne dans **un seul conteneur Docker** sur Coolify (VPS sans carte graphique).
Tu lui parles dans une page web, il t'écoute, réfléchit et te répond à voix haute. Tu peux lui couper la parole.

## Comment ça marche

| Étape | Service principal (gratuit) | Secours automatique |
|---|---|---|
| Oreille (voix → texte) | Groq Whisper `whisper-large-v3-turbo` | faster-whisper `small` sur le serveur |
| Cerveau | Groq `openai/gpt-oss-120b` (ou Gemini, ou ton proxy) | l'autre fournisseur qui a une clé |
| Bouche (texte → voix) | Edge-TTS, voix d'homme `fr-FR-RemyMultilingualNeural` (Rémy) | Piper `fr_FR-tom-medium` sur le serveur |

- Détection de parole Silero et interruptions : intégrées à Pipecat 1.17.
- Audio en WebRTC directement entre le navigateur et le conteneur.
- Mode « tout-en-un » possible : `PIPELINE_MODE=gemini_live` (Gemini Live, voix d'homme `Charon`).

## Sécurité

- Aucune clé dans le code : tout passe par les variables d'environnement de Coolify.
- La page demande un mot de passe (`ACCESS_TOKEN`). Sans lui, `/api/*` répond 401.
  Il voyage dans l'en-tête `Authorization`, jamais dans l'adresse.
- 10 mauvais essais en 15 minutes depuis la même adresse : blocage (429).
- Une seule conversation à la fois, 30 minutes maximum.
- Le conteneur tourne sans droits administrateur.
- `/health` est la seule adresse ouverte sans mot de passe (elle ne renvoie que `ok`).

## Variables d'environnement (à saisir dans Coolify)

| Variable | Obligatoire | Rôle |
|---|---|---|
| `ACCESS_TOKEN` | oui | Mot de passe de la page (32 caractères au hasard ou plus) |
| `GROQ_API_KEY` | oui en mode cascade | Clé Groq (https://console.groq.com/keys) |
| `GOOGLE_API_KEY` | pour Gemini / Gemini Live | Clé Google AI Studio (https://aistudio.google.com/apikey) |
| `WEBRTC_PUBLIC_IP` | oui sur le VPS | `62.77.157.118` |
| `WEBRTC_UDP_PORTS` | non | `40000-40009` (doit correspondre aux ports publiés dans Coolify) |
| `PIPELINE_MODE` | non | `cascade` (défaut) ou `gemini_live` |
| `LLM_PROVIDER` | non | `groq` (défaut), `gemini`, `openai_compatible` |
| `LLM_MODEL` | non | Modèle du fournisseur choisi (vide = défaut) |
| `OPENAI_COMPAT_BASE_URL` / `_API_KEY` / `_MODEL` | si proxy | Pour le proxy « Free Claude Code » |
| `EDGE_TTS_VOICE` | non | `fr-FR-RemyMultilingualNeural` (homme, Rémy) ; autre : `fr-FR-HenriNeural` |
| `PIPER_VOICE` | non | `fr_FR-tom-medium` (homme). Si tu la changes, change aussi l'argument de construction du même nom |
| `LOCAL_WHISPER_MODEL` | non | `small` (ou `base`, plus rapide) |
| `GEMINI_LIVE_MODEL` / `GEMINI_LIVE_VOICE` | non | `gemini-3.1-flash-live-preview` / `Charon` |
| `SYSTEM_PROMPT` | non | Personnalité de l'assistant |
| `SESSION_MAX_MINUTES` | non | `30` |

## Déploiement dans Coolify

1. **New Resource → Public Repository** : `https://github.com/elproduktorone/agent-vocal`, branche `main`, build pack **Dockerfile**.
2. **Domaine** : `https://voix.62-77-157-118.sslip.io` (Coolify fait le HTTPS). Port exposé : `8080`.
3. **Ports Mappings** : `40000-40009:40000-40009/udp` (l'audio WebRTC passe par là).
4. **Variables d'environnement** : voir le tableau, cocher « secret » pour les clés et le mot de passe.
5. **Health check** : chemin `/health`, port `8080`.
6. **Deploy**. La première construction prend plusieurs minutes (téléchargement des modèles de secours).

Pour tout supprimer : supprimer la ressource dans Coolify. Rien d'autre n'est touché (pas de volume, pas de réseau partagé).

## Tests automatiques

À chaque envoi sur `main`, GitHub construit l'image et fait parler un faux navigateur à l'assistant
(sans clé : écoute locale, faux cerveau, Edge-TTS puis secours Piper), et vérifie qu'aucun jeton n'apparaît dans les logs.
