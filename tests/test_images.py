import copy
import unittest
from unittest.mock import patch
from image_client import IMAGE_VERSION, image_update, resolve_article_image
from refresh_images import image_fields, content_fingerprint, apply_plan, json_default, json_object_hook

GOOD={'schema_version':IMAGE_VERSION,'status':'success','image':{
 'image_url':'https://upload.wikimedia.org/photo.jpg','image_source_url':'https://commons.wikimedia.org/wiki/File:photo.jpg',
 'image_license_url':'https://creativecommons.org/licenses/by/4.0/','image_credit':'Photographer / CC BY 4.0','image_license':'CC BY 4.0',
 'image_type':'person_file_photo','image_selection_version':IMAGE_VERSION}}
class ImageTest(unittest.TestCase):
 def test_commons_accepted(self): self.assertEqual(image_update(GOOD)['image_status'],'ready')
 def test_stock_rejected(self):
  r=copy.deepcopy(GOOD);r['image']['image_type']='illustrative_stock';self.assertEqual(image_update(r),{})
 def test_review_and_outage_preserve_existing(self):
  for status in ('review_required','unavailable'):
   self.assertEqual(image_update({**GOOD,'status':status}),{})
 def test_no_match_clears_old_stock(self):
  r=image_update({'schema_version':IMAGE_VERSION,'status':'no_match','reason':'no_licensed_subject_photograph'})
  self.assertEqual(r['image_url'],'');self.assertEqual(r['image_status'],'no_match')
 def test_non_https_rejected(self):
  r=copy.deepcopy(GOOD);r['image']['image_url']='http://example.com/x.jpg';self.assertEqual(image_update(r),{})
 def test_existing_image_can_be_replaced(self):
  import os
  with patch.dict(os.environ,{'ACENEWS_IMAGE_API_TOKEN':'fixture'}),patch('image_client.requests.post') as post:
   post.return_value.json.return_value=GOOD
   result=resolve_article_image({'id':'1','title':'Amit Shah','image_url':'https://old.example/x.jpg'},refresh=True)
   self.assertEqual(result['image_url'],GOOD['image']['image_url']);self.assertTrue(post.call_args.kwargs['json']['refresh'])
 def test_backup_scope(self):
  self.assertEqual(image_fields({'title':'Keep','content':'Keep','image_url':'old','photo_id':'1'}),{'image_url':'old','photo_id':'1'})
 def test_content_conflict_fingerprint(self):
  self.assertNotEqual(content_fingerprint({'title':'Old'}),content_fingerprint({'title':'New'}))
 def test_image_change_does_not_change_content_fingerprint(self):
  self.assertEqual(content_fingerprint({'title':'Same','image_url':'old'}),content_fingerprint({'title':'Same','image_url':'new'}))
 def test_backup_preserves_firestore_nanoseconds(self):
  import json
  from google.api_core.datetime_helpers import DatetimeWithNanoseconds
  stamp=DatetimeWithNanoseconds.from_rfc3339('2026-11-04T00:00:00.123456789Z')
  backup={'image_updated_at':stamp}
  restored=json.loads(json.dumps(backup,default=json_default),object_hook=json_object_hook)
  self.assertEqual(restored['image_updated_at'].rfc3339(),stamp.rfc3339())
 def test_plan_wrong_project_rejected(self):
  with self.assertRaises(ValueError): apply_plan(type('DB',(),{'project':'acenews-a8c01'})(),{'version':IMAGE_VERSION,'project':'wrong','rows':[]})

class SourceImageTests(unittest.TestCase):
 def test_publisher_preview_and_fallbacks_retained(self):
  r=copy.deepcopy(GOOD);r['image'].update(image_type='publisher_photo',image_license='Publisher rights retained',image_fallback_urls=['https://acenews-image-backend.onrender.com/api/v1/media/signed'])
  update=image_update(r)
  self.assertEqual(update['image_status'],'ready');self.assertTrue(update['image_fallback_urls'])
 def test_link_is_forwarded_for_exact_story_lookup(self):
  import os
  with patch.dict(os.environ,{'ACENEWS_IMAGE_API_TOKEN':'fixture'}),patch('image_client.requests.post') as post:
   post.return_value.json.return_value=GOOD
   resolve_article_image({'id':'1','title':'Public story','link':'https://www.thehindu.com/news/story'})
   self.assertEqual(post.call_args.kwargs['json']['link'],'https://www.thehindu.com/news/story')
 def test_temporary_error_retries(self):
  import os
  with patch.dict(os.environ,{'ACENEWS_IMAGE_API_TOKEN':'fixture'}),patch('image_client.requests.post') as post,patch('image_client.time.sleep'):
   from unittest.mock import Mock
   post.side_effect=[Mock(status_code=503),Mock(status_code=200,json=lambda:GOOD)]
   self.assertEqual(resolve_article_image({'id':'1','title':'Public story'})['image_status'],'ready')
   self.assertEqual(post.call_count,2)
 def test_failed_search_does_not_erase_ready_photo(self):
  import os
  with patch.dict(os.environ,{'ACENEWS_IMAGE_API_TOKEN':'fixture'}),patch('image_client.requests.post') as post:
   post.return_value.json.return_value={'schema_version':IMAGE_VERSION,'status':'no_match'}
   self.assertEqual(resolve_article_image({'id':'1','title':'Public story','image_url':'https://example.com/photo.jpg','image_status':'ready'}),{})

if __name__=='__main__':unittest.main()
