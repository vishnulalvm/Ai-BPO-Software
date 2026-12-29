import { CalendarClock, Ellipsis, Play, Plus, Trash2, Waypoints } from "lucide-react";
import { firstTime } from "../lib/entrance";
import { cn, pluralize } from "../lib/format";
import { describeRule, describeWhenInline } from "../lib/schedule";
import { useStore } from "../store/useStore";
import { AgentMark } from "./Badges";
import { Button, IconButton } from "./ui/Button";
import { Switch } from "./ui/Fields";
import { Menu } from "./ui/Menu";
import { Modal } from "./ui/Overlay";

/** Every repeating task in one place: pause, run now or delete. */
export function SchedulesModal({ onNew, onClose }: { onNew: () => void; onClose: () => void }) {
  const schedules = useStore((s) => s.schedules);
  const agents = useStore((s) => s.agents);
  const flows = useStore((s) => s.flows);
  const updateSchedule = useStore((s) => s.updateSchedule);
  const runScheduleNow = useStore((s) => s.runScheduleNow);
  const deleteSchedule = useStore((s) => s.deleteSchedule);

  return (
    <Modal
      title="Repeating tasks"
      description={`Each one gives its ${flows.length ? "agent or flow" : "agent"} a fresh task at its time.`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Close</Button>
          <Button variant="primary" icon={<Plus className="size-4" />} onClick={onNew}>
            New repeating task
          </Button>
        </>
      }
    >
      {schedules.length === 0 ? (
        <div className="flex flex-col items-center gap-3 py-8 text-center">
          <span className="flex size-12 items-center justify-center rounded-2xl bg-accent-soft text-accent">
            <CalendarClock className="size-6" />
          </span>
          <p className="text-label text-ink">Nothing repeats yet</p>
          <p className="max-w-xs text-caption text-ink-2">
            Set up work {flows.length ? "an agent or a flow" : "an agent"} should do on its own, like posting bank entries every morning.
          </p>
        </div>
      ) : (
        <ul className="-mx-2 divide-y divide-line">
          {schedules.map((s, i) => {
            const agent = agents.find((a) => a.id === s.agentId);
            const flow = flows.find((one) => one.id === s.flowId);
            return (
              <li
                key={s.id}
                data-entering={firstTime(`schedule:${s.id}`)}
                style={{ animationDelay: `${i * 30}ms` }}
                className={cn("flex entering:animate-rise-in items-center gap-3 px-2 py-3", s.paused && "opacity-60")}
              >
                {agent && <AgentMark agent={agent} size="sm" />}
                {flow && (
                  <span className="flex size-6 shrink-0 items-center justify-center rounded-[5px] bg-accent-soft text-accent">
                    <Waypoints className="size-3.5" aria-hidden="true" />
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <p className="truncate text-label text-ink">{s.title}</p>
                  <p className="truncate text-caption text-ink-2">
                    {(flow ?? agent) && (
                      <>
                        {(flow ?? agent)?.name}
                        <span aria-hidden="true" className="px-1.5 text-line-2">
                          ·
                        </span>
                      </>
                    )}
                    {describeRule(s.repeat)}
                    <span aria-hidden="true" className="px-1.5 text-line-2">
                      ·
                    </span>
                    {s.paused ? "Paused" : `Next: ${describeWhenInline(s.nextRunAt)}`}
                    {s.runCount > 0 && (
                      <>
                        <span aria-hidden="true" className="px-1.5 text-line-2">
                          ·
                        </span>
                        Ran {pluralize(s.runCount, "time")}
                      </>
                    )}
                  </p>
                </div>
                <Switch
                  checked={!s.paused}
                  onChange={(on) => updateSchedule(s.id, { paused: !on })}
                  label={s.paused ? `Resume ${s.title}` : `Pause ${s.title}`}
                />
                <Menu
                  trigger={(p) => (
                    <IconButton label={`More for ${s.title}`} size="sm" {...p}>
                      <Ellipsis className="size-4" />
                    </IconButton>
                  )}
                  items={[
                    { label: "Run now", icon: <Play />, onSelect: () => runScheduleNow(s.id) },
                    { label: "Delete", icon: <Trash2 />, danger: true, onSelect: () => deleteSchedule(s.id) },
                  ]}
                />
              </li>
            );
          })}
        </ul>
      )}
    </Modal>
  );
}
