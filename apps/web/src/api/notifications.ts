/** A person's own choices about notifications, read when they open that part of Settings. */
import { keepPreviousData, queryOptions } from "@tanstack/react-query";
import { client, unwrap } from "../lib/api";
import { toNotificationChoices } from "./adapt";

/**
 * `role` and `defaults` are in the key because both change what the server answers: a role gets other kinds
 * of news, and the company's switches hold for every kind the person has not chosen themselves.
 */
export const notificationChoicesQuery = (companyId: string, role: string, defaults: number) =>
  queryOptions({
    queryKey: ["company", companyId, "notification-choices", role, defaults],
    queryFn: async ({ signal }) => toNotificationChoices(await unwrap(client.GET("/api/v1/notifications/preferences", { signal }))),
    placeholderData: keepPreviousData,
    staleTime: 0,
    gcTime: 0,
  });
