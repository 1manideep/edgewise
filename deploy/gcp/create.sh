#!/usr/bin/env bash
# create.sh: everything in Google Cloud that the Edgewise demo needs, made once and safe to run again.
#
#   project, billing link, APIs, $BUDGET_USD budget with alerts, service account (least privilege),
#   the secret slots (the race's API key; the compare runner's Claude Code sign-in token), a private
#   network with a firewall that lets in only 80/443 and SSH, one static IP, and one small VM.
#
# Every step first asks "does it exist?" and does nothing if so, so a second run changes nothing and a
# run that stopped half way picks up where it stopped.
#
# This script spends money and changes the account. It runs only when Mani runs it:
#   ./create.sh --dry-run     print every command, change nothing (no login needed)
#   ./create.sh               do it (asks once before it starts)
#   ./create.sh --yes         do it without asking
#
# Steps that only Mani can do are marked MANI in README.md (login, choosing the billing account, DNS).

set -Eeuo pipefail
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
check_runner_settings

usage() { sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --yes | -y) ASSUME_YES=1 ;;
    -h | --help) usage; exit 0 ;;
    *) die "unknown option $arg (try --help)" ;;
  esac
done

# ---------------------------------------------------------------------------------------------------
step "Plan"
info "project       $PROJECT_ID ($PROJECT_NAME)"
info "region/zone   $REGION / $ZONE"
info "machine       $MACHINE_TYPE, $DISK_GB GB $DISK_TYPE boot disk, image $IMAGE_FAMILY"
info "address       $DOMAIN (a static IP is reserved here; the DNS record is added by hand)"
info "budget        \$$BUDGET_USD a month, alerts at 50%, 80%, 100% and forecast 100%"
info "ssh           $SSH_MODE"
if [[ "$RUNNER" == on ]]; then
  info "runner        on: Claude Code $CLAUDE_CODE_VERSION and Relate $RELATE_VERSION on the VM; token slot $RUNNER_SECRET_NAME"
else
  info "runner        off"
fi
if [[ "$IDLE_STOP_MIN" == 0 ]]; then info "idle stop     off (the VM stays on until ./ops.sh stop)"; else info "idle stop     after $IDLE_STOP_MIN idle minutes"; fi
if [[ "$DRY_RUN" == 1 ]]; then info "DRY RUN: nothing below is executed"; fi

if [[ "$DRY_RUN" != 1 ]]; then
  require_login
  info "logged in as  $ACCOUNT"
  confirm "Create these resources and start billing for them?" || die "Stopped, nothing was created."
else
  ACCOUNT="${ACCOUNT:-you@example.com}"
fi

# ---------------------------------------------------------------------------------------------------
step "1. Project"
if probe gcloud projects describe "$PROJECT_ID"; then
  skip "project $PROJECT_ID exists"
else
  create_args=(projects create "$PROJECT_ID" --name="$PROJECT_NAME" --labels=app=edgewise)
  if [[ -n "$ORG_ID" ]]; then create_args+=(--organization="$ORG_ID"); fi
  if [[ -n "$FOLDER_ID" ]]; then create_args+=(--folder="$FOLDER_ID"); fi
  # No --set-as-default: this laptop's gcloud default project is not this one and stays as it is.
  if ! run gcloud "${create_args[@]}"; then
    die "Could not create $PROJECT_ID. Project ids are global: if it is taken, pick another and run again:  PROJECT_ID=edgewise-demo-$RANDOM ./create.sh"
  fi
  ok "created $PROJECT_ID"
fi

# ---------------------------------------------------------------------------------------------------
step "2. Billing account (Mani chooses; it is never picked for him)"
linked="$(capture gcloud billing projects describe "$PROJECT_ID" --format='value(billingAccountName)')"
linked="${linked##*/}"
if [[ -n "$linked" && -z "$BILLING_ACCOUNT" ]]; then
  BILLING_ACCOUNT="$linked"
fi
if [[ -z "$BILLING_ACCOUNT" ]]; then
  if [[ "$DRY_RUN" == 1 ]]; then
    BILLING_ACCOUNT="BILLING-ACCOUNT-ID"
    info "(a real run lists your billing accounts and asks you to pick one)"
  else
    if [[ ! -t 0 ]]; then
      die "Choose the billing account: list them with  gcloud billing accounts list  and run again with BILLING_ACCOUNT=<ACCOUNT_ID>"
    fi
    accounts=()
    while IFS= read -r line; do accounts+=("$line"); done < <(
      gcloud billing accounts list --filter=open=true --format='value(name.basename(),displayName)' 2>/dev/null)
    [[ ${#accounts[@]} -gt 0 ]] || die "No open billing account is visible to $ACCOUNT. Create or get access to one, then run again."
    printf '\nBilling accounts you can use:\n' >&2
    i=1
    for line in "${accounts[@]}"; do printf '  %d) %s\n' "$i" "${line//$'\t'/  }" >&2; i=$((i + 1)); done
    read -r -p "Which one pays for $PROJECT_ID? (number) " pick
    if ! [[ "$pick" =~ ^[0-9]+$ ]] || ((pick < 1 || pick > ${#accounts[@]})); then die "Not a choice."; fi
    BILLING_ACCOUNT="${accounts[$((pick - 1))]%%$'\t'*}"
  fi
fi
if [[ -n "$linked" && "$linked" != "$BILLING_ACCOUNT" ]]; then
  die "$PROJECT_ID is already linked to billing account $linked, not $BILLING_ACCOUNT. Nothing was changed."
fi
if [[ -n "$linked" ]]; then
  skip "billing account $linked is linked"
else
  run gcloud billing projects link "$PROJECT_ID" --billing-account="$BILLING_ACCOUNT"
  ok "linked billing account $BILLING_ACCOUNT"
fi

# ---------------------------------------------------------------------------------------------------
step "3. APIs"
run gcloud services enable \
  compute.googleapis.com \
  secretmanager.googleapis.com \
  iap.googleapis.com \
  oslogin.googleapis.com \
  billingbudgets.googleapis.com \
  cloudresourcemanager.googleapis.com \
  --project "$PROJECT_ID"
ok "compute, secret manager, IAP, OS Login, budgets"

# ---------------------------------------------------------------------------------------------------
step "4. Budget \$$BUDGET_USD a month, with alerts"
budget_name="$PROJECT_ID monthly \$$BUDGET_USD"
existing="$(capture gcloud billing budgets list --billing-account="$BILLING_ACCOUNT" \
  --filter="displayName=\"$budget_name\"" --format='value(name)' --billing-project="$PROJECT_ID")"
if [[ -n "$existing" ]]; then
  skip "budget \"$budget_name\" exists"
else
  project_number="$(capture gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
  project_number="${project_number:-PROJECT-NUMBER}"
  # exclude-all-credits: the cap is on what the project costs, not on what free credits happen to cover.
  run gcloud billing budgets create \
    --billing-account="$BILLING_ACCOUNT" \
    --billing-project="$PROJECT_ID" \
    --display-name="$budget_name" \
    --budget-amount="${BUDGET_USD}USD" \
    --calendar-period=month \
    --filter-projects="projects/$project_number" \
    --credit-types-treatment=exclude-all-credits \
    --threshold-rule=percent=0.5 \
    --threshold-rule=percent=0.8 \
    --threshold-rule=percent=1.0 \
    --threshold-rule=percent=1.0,basis=forecasted-spend
  ok "budget created; alerts go by email to the billing account's administrators"
  info "A budget only warns. It does not stop spending: ./ops.sh stop or ./ops.sh teardown does."
fi

# ---------------------------------------------------------------------------------------------------
step "5. Service account for the VM (least privilege)"
if probe gcloud iam service-accounts describe "$VM_SA_EMAIL" --project "$PROJECT_ID"; then
  skip "service account $VM_SA_EMAIL exists"
else
  run gcloud iam service-accounts create "$VM_SA_NAME" \
    --display-name="Edgewise demo VM" --project "$PROJECT_ID"
  ok "created $VM_SA_EMAIL"
fi
info "It holds no project role at all. Its only permissions are reading the secrets below, one by one."

# ---------------------------------------------------------------------------------------------------
step "6. Secret slot for the race's API key (the value is added later, by hand)"
if probe gcloud secrets describe "$SECRET_NAME" --project "$PROJECT_ID"; then
  skip "secret $SECRET_NAME exists"
else
  run gcloud secrets create "$SECRET_NAME" \
    --replication-policy=user-managed --locations="$REGION" \
    --labels=app=edgewise --project "$PROJECT_ID"
  ok "created the empty secret $SECRET_NAME in $REGION"
fi
# add-iam-policy-binding is idempotent: an existing binding is left as it is.
run gcloud secrets add-iam-policy-binding "$SECRET_NAME" \
  --member="serviceAccount:$VM_SA_EMAIL" --role=roles/secretmanager.secretAccessor \
  --project "$PROJECT_ID" --condition=None >/dev/null
ok "the VM's account may read $SECRET_NAME"
info "Put the key in with:  ./ops.sh secret   (hidden prompt; it is never shown or stored on the laptop)"

if [[ "$RUNNER" == on ]]; then
  step "6b. Secret slot for the compare runner's Claude Code sign-in (added later, by hand)"
  if probe gcloud secrets describe "$RUNNER_SECRET_NAME" --project "$PROJECT_ID"; then
    skip "secret $RUNNER_SECRET_NAME exists"
  else
    run gcloud secrets create "$RUNNER_SECRET_NAME" \
      --replication-policy=user-managed --locations="$REGION" \
      --labels=app=edgewise --project "$PROJECT_ID"
    ok "created the empty secret $RUNNER_SECRET_NAME in $REGION"
  fi
  run gcloud secrets add-iam-policy-binding "$RUNNER_SECRET_NAME" \
    --member="serviceAccount:$VM_SA_EMAIL" --role=roles/secretmanager.secretAccessor \
    --project "$PROJECT_ID" --condition=None >/dev/null
  ok "the VM's account may read $RUNNER_SECRET_NAME"
  info "MANI: make the token with  claude setup-token  and put it in with  ./ops.sh claude-token  (hidden prompt)"
fi
info "The account may read these secrets and nothing else in the project."

# ---------------------------------------------------------------------------------------------------
step "7. Who may log in"
# OS Login ties SSH to the Google account. The account running this script becomes the administrator.
for role in roles/compute.osAdminLogin roles/iap.tunnelResourceAccessor roles/compute.instanceAdmin.v1; do
  run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="user:$ACCOUNT" --role="$role" --condition=None >/dev/null
done
ok "$ACCOUNT: OS Login administrator, IAP tunnel user, instance admin"

# ---------------------------------------------------------------------------------------------------
step "8. Network and firewall (80/443 and SSH, nothing else)"
if probe gcloud compute networks describe "$NETWORK_NAME" --project "$PROJECT_ID"; then
  skip "network $NETWORK_NAME exists"
else
  run gcloud compute networks create "$NETWORK_NAME" --subnet-mode=custom --project "$PROJECT_ID"
  ok "created network $NETWORK_NAME"
fi
if probe gcloud compute networks subnets describe "$SUBNET_NAME" --region "$REGION" --project "$PROJECT_ID"; then
  skip "subnet $SUBNET_NAME exists"
else
  run gcloud compute networks subnets create "$SUBNET_NAME" \
    --network="$NETWORK_NAME" --region="$REGION" --range="$SUBNET_RANGE" --project "$PROJECT_ID"
  ok "created subnet $SUBNET_NAME"
fi

if [[ "$SSH_MODE" == iap ]]; then
  ssh_range="${SSH_SOURCE_RANGES:-$IAP_RANGE}"
elif [[ "$SSH_MODE" == open ]]; then
  ssh_range="${SSH_SOURCE_RANGES:-0.0.0.0/0}"
else
  die "SSH_MODE must be iap or open, not $SSH_MODE"
fi

if probe gcloud compute firewall-rules describe "${VM_NAME}-allow-web" --project "$PROJECT_ID"; then
  skip "firewall ${VM_NAME}-allow-web exists"
else
  run gcloud compute firewall-rules create "${VM_NAME}-allow-web" \
    --network="$NETWORK_NAME" --direction=INGRESS --action=ALLOW --rules=tcp:80,tcp:443 \
    --source-ranges=0.0.0.0/0 --target-tags="$VM_NAME" --project "$PROJECT_ID" \
    --description="Public web: HTTP (certificate checks and redirect) and HTTPS"
  ok "allow tcp 80 and 443 from anywhere"
fi
if probe gcloud compute firewall-rules describe "${VM_NAME}-allow-ssh" --project "$PROJECT_ID"; then
  skip "firewall ${VM_NAME}-allow-ssh exists"
else
  run gcloud compute firewall-rules create "${VM_NAME}-allow-ssh" \
    --network="$NETWORK_NAME" --direction=INGRESS --action=ALLOW --rules=tcp:22 \
    --source-ranges="$ssh_range" --target-tags="$VM_NAME" --project "$PROJECT_ID" \
    --description="SSH ($SSH_MODE)"
  ok "allow tcp 22 from $ssh_range"
fi
info "No other ingress rule exists, so everything else is refused by the network's implied deny."

# ---------------------------------------------------------------------------------------------------
step "9. Static IP"
if probe gcloud compute addresses describe "$ADDRESS_NAME" --region "$REGION" --project "$PROJECT_ID"; then
  skip "address $ADDRESS_NAME exists"
else
  run gcloud compute addresses create "$ADDRESS_NAME" --region "$REGION" --project "$PROJECT_ID"
  ok "reserved $ADDRESS_NAME"
fi
IP="$(capture gcloud compute addresses describe "$ADDRESS_NAME" --region "$REGION" --project "$PROJECT_ID" --format='value(address)')"
IP="${IP:-<the reserved address>}"

# ---------------------------------------------------------------------------------------------------
step "10. The VM"
if probe gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID"; then
  skip "VM $VM_NAME exists"
else
  if [[ "$DRY_RUN" != 1 ]] && ! probe gcloud compute images describe-from-family "$IMAGE_FAMILY" --project "$IMAGE_PROJECT"; then
    die "No image family $IMAGE_FAMILY in $IMAGE_PROJECT. The service needs Python 3.13 (Debian 13); list families with: gcloud compute images list --project $IMAGE_PROJECT --filter='family~debian'"
  fi
  run gcloud compute instances create "$VM_NAME" \
    --project "$PROJECT_ID" --zone "$ZONE" \
    --machine-type "$MACHINE_TYPE" \
    --image-family "$IMAGE_FAMILY" --image-project "$IMAGE_PROJECT" \
    --boot-disk-size "${DISK_GB}GB" --boot-disk-type "$DISK_TYPE" \
    --network-interface="subnet=$SUBNET_NAME,address=$ADDRESS_NAME,network-tier=PREMIUM" \
    --tags "$VM_NAME" \
    --service-account "$VM_SA_EMAIL" --scopes cloud-platform \
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
    --metadata enable-oslogin=TRUE \
    --labels app=edgewise \
    --deletion-protection
  ok "created $VM_NAME"
fi

# ---------------------------------------------------------------------------------------------------
step "Done"
cat >&2 <<EOF

The cloud side is ready. What is left, in order (see README.md):

  MANI  add this DNS record where manideep.info is managed, then wait for it to resolve:

          Type  A
          Name  edgewise            (the full name is $DOMAIN)
          Value $IP
          TTL   300

  then  ./provision.sh      install Python, Caddy and the services on the VM (once)
        ./update.sh --store demo=<path to the demo store>
        ./ops.sh secret     only when the race needs its API key

EOF
if [[ "$RUNNER" == on ]]; then
  cat >&2 <<'EOF'
  MANI  claude setup-token      on the laptop: a browser sign-in, then it prints a long-lived token
        ./ops.sh claude-token   paste that token at the hidden prompt; the compare runner goes live
        ./ops.sh runner check   everything it needs, in one list

EOF
fi
