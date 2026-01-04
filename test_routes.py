from main import app

with app.test_client() as client:
    response = client.post('/api/youtube/setCookie', 
                          json={'cookie': 'test'}, 
                          content_type='application/json')
    print('Status:', response.status_code)
    print('Response:', response.get_json())
    
    response = client.get('/api/youtube/checkCookie')
    print('Check Status:', response.status_code)
    print('Check Response:', response.get_json())