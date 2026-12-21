export type TaxCategory = 'monthly_ko' | 'monthly_otsu' | 'daily_hei';

export interface UserResponse {
  id: string;
  name: string;
  full_name: string;
  name_kana?: string | null;
  department?: string | null;
  worker_id?: string | null;
  hourly_wage?: number | null;
  commuting_allowance?: number | null;
  tax_category?: TaxCategory;
  email: string;
  role: 'admin' | 'employee';
  is_active: boolean;
  created_at: string;
  updated_at: string;
  has_face_data?: boolean;
}

export interface UsersListResponse {
  users: UserResponse[];
}

export interface UserCreateRequest {
  id: string;
  name: string;
  full_name: string;
  name_kana?: string;
  department?: string;
  worker_id?: string;
  hourly_wage?: number | null;
  commuting_allowance?: number | null;
  tax_category?: TaxCategory;
  email: string;
  role: 'admin' | 'employee';
}

export interface UserPatchRequest {
  name?: string;
  full_name?: string;
  name_kana?: string;
  department?: string;
  worker_id?: string;
  hourly_wage?: number | null;
  commuting_allowance?: number | null;
  tax_category?: TaxCategory;
  email?: string;
  role?: 'admin' | 'employee';
  is_active?: boolean;
}

export interface MeProfileUpdateRequest {
  name?: string;
  full_name?: string;
  name_kana?: string;
  department?: string;
  worker_id?: string;
}

export interface MeCardPatchRequest {
  name?: string | null;
}

export interface MeCardRegistrationRequest {
  card_idm: string;
  name?: string;
}

export interface MeCardRegistrationResponse {
  card_id: string;
  card_idm: string;
  name: string | null;
  is_active: boolean;
}

export interface MeCardListItem {
  card_id: string;
  card_idm: string;
  name: string | null;
  is_active: boolean;
  created_at: string;
}

export interface EmailChangeRequestCreate {
  new_email: string;
}

export interface EmailChangeRequestAcceptedResponse {
  status: 'pending_confirmation';
  requested_email: string;
  expires_at?: string;
}



export interface EmailVerificationConfirmRequest {
  token: string;
}

export interface EmailVerificationConfirmResponse {
  verification_type: 'signup' | 'email_change';
  email: string;
  status: 'confirmed';
}
