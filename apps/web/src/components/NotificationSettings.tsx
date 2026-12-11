import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { notificationChoicesQuery } from "../api/notifications";
import { toNotificationChoices } from "../api/adapt";
import { chooseNotification } from "../api/writes";
import { errorMessage } from "../lib/api";
import { COMPANY_SWITCH, GROUPS, GROUP_WORDS, hourLabel } from "../lib/notifications";
import { useShell, type ComputerSwitch } from "../platform/shell";
import { useCan, useMembership } from "../store/useSession";
import { useStore, type Saved } from "../store/useStore";
import type { NotificationChoice, NotificationChoices, Settings } from "../types";
import { Button } from "./ui/Button";
import { Switch } from "./ui/Fields";

type Channel = "app" | "email";

const detailOf = (choice: NotificationChoice, digestHour: number) =>
  choice.group === "daily_digest"
    ? `An email after ${hourLabel(digestHour)}. ${GROUP_WORDS.daily_digest.detail}`
    : GROUP_WORDS[choice.group].detail;

/** The signed-in person's own choices: what they are told in Opsdesk, and what also comes by email. */
function OwnChoices() {
  const membership = useMembership();
  const companyId = membership?.company.id ?? "";
  const defaults = useStore((s) => s.settings.version);
  const toast = useStore((s) => s.toast);
  const queryClient = useQueryClient();
  const query = notificationChoicesQuery(companyId, membership?.role ?? "", defaults);
  const { data, error, isFetching, refetch } = useQuery({ ...query, enabled: Boolean(companyId) });
  /** Changes go out one after the other: each answer holds every choice, and the last one has to be the last sent. */
  const sending = useRef<Promise<unknown>>(Promise.resolve());

  if (!data) {
    if (error && !isFetching) {
      return (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-caption text-ink-2">
          <span>We couldn't load your choices. {errorMessage(error)}</span>
          <Button size="sm" onClick={() => void refetch()}>
            Try again
          </Button>
        </div>
      );
    }
    return (
      <p role="status" className="text-caption text-ink-2">
        Loading your choices…
      </p>
    );
  }

  const show = (change: (shown: NotificationChoices) => NotificationChoices) =>
    queryClient.setQueryData(query.queryKey, (shown) => (shown ? change(shown) : shown));

  const choose = (choice: NotificationChoice, channel: Channel, on: boolean) => {
    const before = choice[channel];
    const put = (value: boolean | undefined) =>
      show((shown) => ({ ...shown, choices: shown.choices.map((c) => (c.group === choice.group ? { ...c, [channel]: value } : c)) }));
    put(on);
    sending.current = sending.current.then(async () => {
      try {
        const saved = toNotificationChoices(await chooseNotification({ group: choice.group, channel, on }));
        show(() => saved);
      } catch (failure) {
        put(before);
        toast(errorMessage(failure), "failure");
      }
    });
  };

  return (
    <>
      {!data.emailReady && (
        <p className="mb-4 rounded-lg border border-line bg-paper px-4 py-3 text-caption text-ink-2">
          Opsdesk cannot send email yet, so nothing goes out by email. What you choose here is kept for when it can.
        </p>
      )}
      <table className="w-full border-collapse text-start">
        <caption className="sr-only">What you are told, in Opsdesk and by email</caption>
        <thead>
          <tr className="border-b border-line text-caption text-ink-2">
            <th scope="col" className="pb-2 text-start font-medium">
              Tell me about
            </th>
            <th scope="col" className="w-20 pb-2 text-center font-medium">
              In Opsdesk
            </th>
            <th scope="col" className="w-16 pb-2 text-center font-medium">
              Email
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {data.choices.map((choice) => {
            const { label } = GROUP_WORDS[choice.group];
            return (
              <tr key={choice.group}>
                <th scope="row" className="py-3 pe-4 text-start align-top font-normal">
                  <span className="block text-label">{label}</span>
                  <span className="mt-0.5 block max-w-[60ch] text-caption text-ink-2">{detailOf(choice, data.digestHour)}</span>
                </th>
                <td className="py-3 text-center align-top">
                  {choice.app === undefined ? (
                    <span className="text-caption text-ink-3">Email only</span>
                  ) : (
                    <Switch checked={choice.app} onChange={(on) => choose(choice, "app", on)} label={`${label}, in Opsdesk`} />
                  )}
                </td>
                <td className="py-3 text-center align-top">
                  <Switch checked={choice.email} onChange={(on) => choose(choice, "email", on)} label={`${label}, by email`} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-4 text-caption text-ink-2">
        Email goes to <span className="text-ink">{data.address}</span>, the address you sign in with.
      </p>
    </>
  );
}

interface Props {
  settings: Settings;
  update: (patch: Partial<Omit<Settings, "version">>) => Promise<Saved>;
}

/** What people get by email until they choose for themselves. For the people who may change the company's settings. */
function CompanyDefaults({ settings, update }: Props) {
  const switches = settings.notifications;
  return (
    <div className="mt-6 border-t border-line pt-5">
      <h3 className="text-label">For people who have not chosen</h3>
      <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">
        What members of this company get by email until they choose for themselves. In Opsdesk, everyone is told what concerns them.
      </p>
      <ul className="mt-3 divide-y divide-line">
        {GROUPS.map((group) => {
          const key = COMPANY_SWITCH[group];
          const label = `${GROUP_WORDS[group].label} by email`;
          return (
            <li key={group} className="flex items-center justify-between gap-4 py-2.5 last:pb-0">
              <span className="text-label font-normal">{label}</span>
              <Switch
                checked={switches[key]}
                onChange={(on) => void update({ notifications: { ...switches, [key]: on } })}
                label={`${label}, for people who have not chosen`}
              />
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** One setting of the desktop app, read from the computer and changed there. */
function useComputerSwitch(name: string, setting: ComputerSwitch) {
  const queryClient = useQueryClient();
  const toast = useStore((s) => s.toast);
  const queryKey = ["this-computer", name];
  const { data } = useQuery({ queryKey, queryFn: () => setting.on(), staleTime: 0, gcTime: 0, retry: false });
  const change = async (on: boolean) => {
    try {
      queryClient.setQueryData(queryKey, await setting.set(on));
    } catch {
      toast("We couldn't change that on this computer. Try again.", "failure");
    }
  };
  return [data, change] as const;
}

/**
 * The desktop app only: what Opsdesk does on this computer. Kept by the computer, not by the account, so
 * the same person can have it differently at home and in the office.
 */
function ThisComputer({ startAtLogin, notices }: { startAtLogin: ComputerSwitch; notices: ComputerSwitch }) {
  const [starts, setStarts] = useComputerSwitch("start-at-login", startAtLogin);
  const [allowed, allow] = useComputerSwitch("notices", notices);
  return (
    <div className="mt-6 border-t border-line pt-5">
      <h3 className="text-label">On this computer</h3>
      <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">
        Opsdesk shows a notification on this computer when its window is closed or behind other windows. Closing the window leaves Opsdesk
        running in the tray. To end it, choose Quit Opsdesk there.
      </p>
      <ul className="mt-3 divide-y divide-line">
        <li className="flex items-center justify-between gap-4 py-2.5">
          <span className="text-label font-normal">Open Opsdesk when I sign in to this computer</span>
          <Switch
            checked={starts ?? false}
            disabled={starts === undefined}
            onChange={(on) => void setStarts(on)}
            label="Open Opsdesk when I sign in to this computer"
          />
        </li>
        <li className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-2.5 last:pb-0">
          <span className="text-label font-normal">Notifications on this computer</span>
          {allowed === undefined ? null : allowed ? (
            <span className="text-caption text-ink-2">Allowed</span>
          ) : (
            <span className="flex flex-wrap items-center gap-3">
              <span className="max-w-[40ch] text-caption text-ink-2">
                Not allowed. If the button does nothing, allow them for Opsdesk in this computer's notification settings.
              </span>
              <Button size="sm" onClick={() => void allow(true)}>
                Allow notifications
              </Button>
            </span>
          )}
        </li>
      </ul>
    </div>
  );
}

/**
 * Settings, Notifications: a person's own choices, in the desktop app what it does on this computer, and
 * for admins and owners the company's defaults.
 */
export function NotificationSettings(props: Props) {
  const canEdit = useCan("settings.edit");
  const { startAtLogin, notices } = useShell();
  return (
    <>
      <OwnChoices />
      {startAtLogin && notices && <ThisComputer startAtLogin={startAtLogin} notices={notices} />}
      {canEdit && <CompanyDefaults {...props} />}
    </>
  );
}
