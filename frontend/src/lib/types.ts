// Exact TypeScript mirrors of the verified Twiggy Genie backend API and SSE contracts.

export const CITIES = [
  "Bengaluru",
  "Chennai",
  "Delhi",
  "Hyderabad",
  "Mumbai",
  "Pune",
] as const;

export const DIET_OPTIONS = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-Vegetarian" },
] as const;

export const ALLERGEN_OPTIONS = [
  { code: "dairy", label: "Dairy" },
  { code: "egg", label: "Egg" },
  { code: "gluten", label: "Gluten" },
  { code: "peanut", label: "Peanut" },
  { code: "shellfish", label: "Shellfish" },
  { code: "soy", label: "Soy" },
  { code: "tree_nut", label: "Tree Nut" },
] as const;

export type DietValue = "veg" | "jain" | "egg" | "eggetarian" | "nonveg";

export interface UserProfile {
  id: string;
  email: string;
  name: string;
  city: string;
  diet: string; // backend stores canonical "veg" | "jain" | "egg" | "nonveg"
  allergens: string[];
  budget: number | null;
  default_address: string | null;
  delivery_lat: number | null;
  delivery_lng: number | null;
  created_at: string;
  updated_at: string;
}

export interface AuthResponse {
  token: string;
  token_type: "bearer";
  token_id: string;
  label?: string;
  expires_at: string | null;
  user: UserProfile;
}

export interface RegisterPayload {
  name: string;
  email: string;
  password: string;
  city: string;
  diet: DietValue;
  allergens: string[];
  budget?: number | null;
  default_address?: string | null;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface EvalProfilePayload {
  profile: {
    diet: DietValue;
    allergens: string[];
    city: string;
    budget?: number | null;
    name?: string | null;
    default_address?: string | null;
  };
}

export interface ProfileUpdatePayload {
  name?: string;
  city?: string;
  diet?: DietValue;
  allergens?: string[];
  budget?: number | null;
  default_address?: string | null;
}

export interface CartRestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  open_hours: string;
  is_open: boolean;
  is_orderable_now: boolean;
}

export interface CartItem {
  item_id?: string;
  dish_id: string;
  name: string;
  veg_type?: string;
  jain_friendly?: boolean;
  spice_level?: number;
  allergens?: string[];
  quantity: number;
  unit_price: number;
  item_subtotal: number;
  prep_minutes?: number;
}

export interface CartSnapshot {
  cart_id?: string | null;
  restaurant?: CartRestaurantSummary | null;
  items: CartItem[];
  item_count: number;
  subtotal: number;
  currency?: string;
  updated_at?: string | null;
}

export interface OrderPreviewItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  item_subtotal: number;
  veg_type?: string;
  jain_friendly?: boolean;
  allergens?: string[];
  prep_minutes?: number;
}

export interface OrderPreviewPayload {
  confirmation_id: string | null;
  expires_at: string | null;
  restaurant: CartRestaurantSummary;
  items: OrderPreviewItem[];
  item_count: number;
  subtotal: number;
  delivery_fee: number;
  tax: number;
  total: number;
  currency: string;
  distance_km: number | null;
  prep_minutes: number | null;
  travel_minutes: number | null;
  eta_minutes: number | null;
  coords_source: string;
  delivery_address: string;
  budget_limit: number | null;
  over_budget: boolean;
  budget_acknowledgement_required: boolean;
  budget_acknowledged: boolean;
  requires_high_value_confirm: boolean;
  high_value_threshold_inr: number;
  warnings: string[];
}

export interface OrderItemSnapshot {
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price: number;
  item_subtotal: number;
}

export interface OrderStageEvent {
  stage: string;
  completed: boolean;
  timestamp: string | null;
}

export interface TrackedOrder {
  order_id: string;
  status: string;
  restaurant_id: string;
  restaurant_name: string;
  items: OrderItemSnapshot[];
  item_count: number;
  subtotal: number;
  delivery_fee: number;
  tax: number;
  total: number;
  currency: string;
  distance_km: number;
  eta_minutes: number;
  delivery_address: string;
  placed_at: string;
  accepted_at: string | null;
  preparing_at: string | null;
  out_for_delivery_at: string | null;
  delivered_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  updated_at: string;
  timeline: OrderStageEvent[];
}

export interface ToolTrace {
  step: number;
  tool_name: string;
  arguments?: Record<string, unknown>;
  status?: "running" | "success" | "error";
  is_error?: boolean;
  summary?: string;
  data?: Record<string, unknown>;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "tool";
  content: string;
  tool_traces: ToolTrace[];
  created_at: string;
  isStreaming?: boolean;
  isClarification?: boolean;
  /** Client-side note pushed by the live order-status stream (G3). */
  isLiveUpdate?: boolean;
}

export interface ConversationSummary {
  id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail {
  id: string;
  title: string | null;
  messages: Array<{
    id: string;
    role: string;
    content: string;
    tool_traces: ToolTrace[];
    created_at: string;
  }>;
  created_at: string;
  updated_at: string;
}

export interface ParsedSSEEvent {
  event: string;
  data: Record<string, unknown>;
}

export const ORDER_STAGES = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;

export const TOOL_ACTIVITY_LABELS: Record<string, string> = {
  search_restaurants: "Searching restaurants",
  get_menu: "Looking up a menu",
  add_to_cart: "Updating the cart",
  view_cart: "Checking your cart",
  preview_order: "Preparing an order preview",
  place_order: "Placing an order",
  track_order: "Tracking an order",
  cancel_order: "Cancelling an order",
};

export function formatDietLabel(diet: string): string {
  if (diet === "egg" || diet === "eggetarian") return "Eggetarian";
  if (diet === "veg") return "Vegetarian";
  if (diet === "jain") return "Jain";
  if (diet === "nonveg") return "Non-Vegetarian";
  return diet;
}

export function formatINR(amount: number): string {
  return `₹${amount.toLocaleString("en-IN")}`;
}
