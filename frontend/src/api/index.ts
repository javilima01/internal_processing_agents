import { IS_DEMO } from "../config";
import type { MailroomApi } from "../types";
import { createHttpApi } from "./client";
import { createMockApi } from "./mock";

/** One API instance for the lifetime of the app. Mode changes reload the page. */
export const api: MailroomApi = IS_DEMO ? createMockApi() : createHttpApi();
