/** 백엔드 응답·요청 타입. FastAPI의 OpenAPI 스키마(/openapi.json)와 이름과 필드가 같다. */

export type Provider = "kakao" | "google";
export type Page<T> = { items: T[]; next_cursor: string | null };

export type ActivityType = "walk" | "vet" | "grooming" | "other";
export type TimeOfDay = "morning" | "afternoon" | "evening";
export type ScheduleType = "vet" | "medication" | "vaccination" | "grooming" | "hygiene" | "walk" | "exercise" | "care" | "training" | "outing" | "other";
export type VisitType = "consultation" | "test" | "prescription" | "vaccination";
export type DocumentType = "diagnosis" | "test_result" | "prescription" | "other";

/** 내 계정 (6.2) */
export type Me = {
  id: string;
  provider: Provider;
  provider_email: string | null;
  pet_id: string | null;
  created_at: string;
};

/** 반려동물 (6.4) */
export type Pet = {
  id: string;
  name: string;
  species: "dog" | "cat";
  age_value: number;
  age_unit: "year" | "month";
  age_reference_date: string;
  birth_date: string | null;
  adopted_on: string | null;
  display_age: string;
  profile_photo_url: string | null;
};

/** 반려동물 등록 요청 (API-017) */
export type PetCreate = {
  name: string;
  species: "dog" | "cat";
  age_value: number;
  age_unit: "year" | "month";
  birth_date?: string | null;
  adopted_on?: string | null;
};

/** 홈 요약 (6.40) */
export type Home = {
  recent_posts: FeedPost[];
  recent_activities: Activity[];
  recent_health_notes: HealthNote[];
  recent_medical_visits: MedicalVisit[];
  upcoming_occurrences: Occurrence[];
};

/** 활동 (6.15) */
export type Activity = {
  id: string;
  activity_type: ActivityType;
  title: string;
  description: string | null;
  occurred_on: string;
  date_source: "user" | "posting_default" | "document";
  time_of_day: TimeOfDay | null;
  occurred_time: string | null;
  posted_at: string;
  input_source: "text" | "voice" | "document";
  feed_posts: Ref[];
};

/** 활동 수정 요청 (API-030). 보낸 필드만 바꾼다. */
export type ActivityUpdate = {
  activity_type?: ActivityType | null;
  title?: string | null;
  description?: string | null;
  occurred_on?: string | null;
  time_of_day?: TimeOfDay | null;
  occurred_time?: string | null;
};

/** 캘린더 날짜 (6.34) */
export type CalendarDay = {
  date: string;
  activities: Activity[];
  occurrences: Occurrence[];
};

/** 월 캘린더 (6.35). 활동이나 일정이 있는 날짜만 준다. */
export type Calendar = {
  month: string;
  days: CalendarDay[];
};

/** 일정 회차 (6.32) */
export type Occurrence = {
  id: string;
  schedule_id: string;
  title: string;
  schedule_type: ScheduleType;
  occurs_on: string;
  start_time: string | null;
  is_recurring: boolean;
  recurrence_text: string | null;
  status: "planned" | "done" | "skipped";
  activity: Ref | null;
  remind_at: string | null;
};

/** 일정 회차 수정 요청 (API-071). 이 회차만 바꾼다. */
export type OccurrenceUpdate = {
  title?: string | null;
  occurs_on?: string | null;
  start_time?: string | null;
  status?: "planned" | "done" | "skipped" | null;
  activity_id?: string | null;
};

/** 일정 (6.33) */
export type Schedule = {
  id: string;
  title: string;
  schedule_type: ScheduleType;
  starts_on: string;
  start_time: string | null;
  rrule: string | null;
  ends_on: string | null;
  recurrence_text: string | null;
  next_occurs_on: string | null;
};

/** 일정 전체 수정 요청 (API-073). apply_from 이후의 예정 회차에만 적용한다. */
export type ScheduleUpdate = {
  title?: string | null;
  schedule_type?: ScheduleType | null;
  start_time?: string | null;
  rrule?: string | null;
  ends_on?: string | null;
  apply_from?: string | null;
};

/** 사진 (6.16) */
export type Photo = {
  id: string;
  post_id: string | null;
  position: number | null;
  image_url: string;
  thumbnail_url: string;
  width: number;
  height: number;
  comment: string | null;
  taken_on: string | null;
  taken_source: "user" | "exif" | null;
  posted_at: string;
  review_status: "pending" | "passed" | "needs_check" | "failed";
  review_reason: string | null;
};

/** 피드 게시물 (6.17) */
export type FeedPost = {
  id: string;
  content: string | null;
  photos: Photo[];
  tags: string[];
  activity_date: string;
  activity_date_source: "user" | "posting_default";
  posted_at: string;
  activity: Ref | null;
};

/** 게시물 수정 요청 (API-086). 보낸 필드만 바꾸며, 보냈는지는 model_fields_set으로 확인한다. */
export type FeedPostUpdate = {
  content?: string | null;
  tags?: string[] | null;
  activity_date?: string | null;
  update_linked_activity?: boolean | null;
};

/** 월별 개수 (6.29) */
export type FeedMonth = {
  month: string;
  post_count: number;
  photo_count: number;
};

/** 피드 검색 조건 (6.6). 모두 비어 있으면 검색하지 않는다. */
export type SearchConditions = {
  date_from: string | null;
  date_to: string | null;
  activity_types: (ActivityType)[];
  tags: string[];
  keywords: string[];
};

/** 피드 검색 결과 (6.41) */
export type FeedSearchResult = {
  conditions: SearchConditions;
  items: FeedPost[];
  next_cursor: string | null;
};

/** AI가 제안한 사진 그룹 (6.18) */
export type PhotoGroup = {
  photo_ids: string[];
  label: string;
  content: string | null;
  activity_type: ActivityType | null;
  activity_key: string | null;
  activity_date: string;
  uncertain: boolean;
};

/** 보호자가 확인한 그룹 (6.19) */
export type PhotoGroupInput = {
  photo_ids: string[];
  content?: string | null;
  activity_type?: ActivityType | null;
  activity_key?: string | null;
  activity_date: string;
  tags?: string[];
};

/** 사진 업로드 (6.20) */
export type PhotoUpload = {
  id: string;
  status: "reviewing" | "awaiting_confirmation" | "completed" | "cancelled";
  photos: Photo[];
  reviewed_count: number;
  groups: PhotoGroup[];
  feed_posts: Ref[];
  expires_at: string;
};

/** 몸무게 (6.22) */
export type Weight = {
  id: string;
  measured_on: string;
  weight_kg: number;
  source: "chat" | "document";
  medical_visit_id: string | null;
};

/** 건강 메모 (6.23) */
export type HealthNote = {
  id: string;
  noted_on: string;
  note_type: "symptom" | "medication" | "other";
  content: string;
  medical_visit_id: string | null;
};

/** 건강 프로필 (6.21). 요청(API-042)에도 같이 쓴다. null은 미기록, none은 확인 후 없음이다. */
export type HealthProfile = {
  is_neutered: boolean | null;
  allergy_status: "none" | "exists" | null;
  allergy_note: string | null;
  condition_status: "none" | "exists" | null;
  condition_note: string | null;
};

/** 진료 세부 항목 (6.24). 요청에도 같이 쓴다. */
export type MedicalItem = {
  category: "test" | "prescription" | "vaccination" | "finding";
  name: string;
  value: string | null;
  unit: string | null;
  note: string | null;
};

/** 진료 문서 초안 (6.26). 읽지 못한 값은 null이고 uncertain에 필드 이름을 적는다. */
export type MedicalDraft = {
  visited_on: string | null;
  hospital_name: string | null;
  visit_type: VisitType | null;
  summary: string | null;
  items: MedicalItem[];
  document_type: DocumentType | null;
  weight_kg: number | null;
  uncertain: string[];
};

/** 진료 문서 처리 (6.27) */
export type MedicalDocument = {
  id: string;
  status: "uploaded" | "processing" | "needs_confirmation" | "review" | "completed" | "cancelled" | "failed" | "expired";
  masked_count: number;
  unresolved_labels: string[];
  draft: MedicalDraft | null;
  duplicate_visits: Ref[];
  same_visit_activities: Ref[];
  medical_visit_id: string | null;
  error_code: string | null;
  expires_at: string;
};

/** 진료 기록 (6.25) */
export type MedicalVisit = {
  id: string;
  activity: Ref | null;
  visited_on: string;
  hospital_name: string | null;
  visit_type: VisitType;
  summary: string;
  items: MedicalItem[];
  document_type: DocumentType;
  entry_method: "extracted" | "manual";
  approved_at: string;
};

/** 진료 기록 직접 입력 요청 (API-095) */
export type MedicalVisitCreate = {
  visited_on: string;
  hospital_name?: string | null;
  visit_type: VisitType;
  summary: string;
  items?: MedicalItem[];
  document_type: DocumentType;
  weight_kg?: number | null;
  acknowledge_duplicate?: boolean;
  visit_choice?: "same_visit" | "new_visit" | null;
  activity_id?: string | null;
  document_id?: string | null;
};

/** 대화 (6.5) */
export type Conversation = {
  id: string;
  title: string;
  state: "idle" | "awaiting_clarification";
  last_message_at: string | null;
  created_at: string;
};

/** 접속했을 때 먼저 건네는 말. ask는 챗봇에서 답을 받는다 */
export type CheckIn = {
  kind: "upcoming" | "ask";
  key: string;
  title: string;
  body: string;
  conversation_id: string | null;
  target_date: string;
};

/** 대화 상세 (6.7) */
export type ConversationDetail = {
  id: string;
  title: string;
  state: "idle" | "awaiting_clarification";
  last_message_at: string | null;
  created_at: string;
  search_conditions: SearchConditions | null;
  search_post_ids: string[];
};

/** 메시지 (6.12) */
/** 새 대화 첫머리의 인사 (API-101). 버튼은 입력창에 글을 채운다 */
export type Greeting = { key: string; text: string; replies: { label: string; text: string }[] };

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  input_source: "text" | "voice" | null;
  photo_upload_id: string | null;
  photo_ids: string[];
  /** 결과 카드 위에 보여 주는 받아주는 말 */
  opening: string | null;
  cards: Card[];
  sources: Source[];
  created_at: string;
};

/** 결과 카드 (6.8) */
export type Card = {
  kind: "saved" | "question" | "follow_up" | "photo_review" | "draft" | "warning" | "answer" | "search_results" | "notice";
  title: string;
  body: string | null;
  target: Ref | null;
  target_deleted: boolean;
  details: CardDetail[];
  post_ids: string[];
  photo_upload_id: string | null;
  actions: CardAction[];
};

/** 카드 버튼 (6.10) */
export type CardAction = {
  id: string;
  label: string;
};

/** 카드 항목 (6.9) */
export type CardDetail = {
  label: string;
  value: string;
  badge: string | null;
};

/** 정보 출처 (6.11) */
export type Source = {
  title: string;
  source_org: string;
  source_url: string;
  source_updated_on: string;
};

/** 챗봇 응답 (6.13) */
export type ChatReply = {
  user_message: Message;
  assistant_message: Message;
  conversation_state: "idle" | "awaiting_clarification";
};

/** 받은 알림 (6.38) */
export type Notification = {
  id: string;
  notification_type: "schedule" | "anniversary" | "inactive" | "stats_report";
  report_period: "week" | "month" | null;
  pet_id: string | null;
  title: string;
  body: string;
  target: Ref | null;
  target_date: string | null;
  is_read: boolean;
  email_status: "none" | "pending" | "sent" | "failed" | "cancelled";
  created_at: string;
};

/** 알림 설정 (6.3) */
export type NotificationSettings = {
  email: string | null;
  email_verified: boolean;
  email_enabled: boolean;
};

/** 활동 통계 (6.37). 기록이 없으면 counts는 0이 아니라 null이다. */
export type Stats = {
  period: "week" | "month";
  start_date: string;
  end_date: string;
  has_records: boolean;
  counts: ActivityCounts | null;
  days_without_records: number;
  walk_trend: TrendPoint[];
};

/** 주간·월간 리포트. 기록이 없는 기간은 null을 받는다. */
export type Report = {
  period: "week" | "month";
  start_date: string;
  end_date: string;
  is_finished: boolean;
  counts: ActivityCounts;
  walk_minutes: number | null;
  timed_walks: number;
  place: string | null;
  place_visits: number;
  weight: { weight_kg: number; previous_kg: number | null } | null;
  photos: { post_id: string; thumbnail_url: string }[];
  line: string;
  is_writing: boolean;
};

/** 주별 산책 횟수 (6.36). 그 주에 활동 기록이 없으면 count는 null이다. */
export type TrendPoint = {
  week_start: string;
  count: number | null;
};

/** 활동 횟수 (6.28) */
export type ActivityCounts = {
  walk: number;
  vet: number;
  grooming: number;
};

/** 앨범 (6.31) */
export type Album = {
  id: string;
  status: "preparing" | "review" | "rendering" | "completed" | "failed";
  title: string;
  topic: string | null;
  period_start: string;
  period_end: string;
  pages: AlbumPage[];
  error_code: string | null;
};

/** 앨범 쪽 (6.30) */
export type AlbumPage = {
  photo_ids: string[];
  text: string | null;
  layout: "single" | "two" | "grid";
};

/** 기록 참조 (6.1) */
export type Ref = {
  type: "activity" | "feed_post" | "photo" | "weight" | "health_note" | "medical_visit" | "medical_document" | "schedule" | "occurrence" | "conversation";
  id: string;
  date: string | null;
};

/** 음성 세션 (6.14) */
export type VoiceSession = {
  client_secret: string;
  expires_at: string;
  model: "gpt-live-transcribe";
};
